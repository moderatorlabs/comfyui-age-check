"""Age Check: holds back images in which someone looks under the age you set.

Each checked image is sent to https://api.moderatorlabs.com/v1/check as a JPEG. Holding an image is a normal result, not
an error. The node raises only when an image could not be checked, so that it is never let through.
"""
import io
import json
import logging
import os
import time

import numpy as np
import requests
import torch
from PIL import Image

import comfy.model_management
import folder_paths
from comfy_execution.graph import ExecutionBlocker

VERSION = "1.0.1"
API = "https://api.moderatorlabs.com/v1/check"
GET_KEY = "https://moderatorlabs.com/login?utm_source=comfyui"
KEY_VARIABLE = "MODERATOR_LABS_KEY"
LONGEST_SIDE = 2048           # the API shrinks larger images to this before it reads them
RETRY_AFTER = (1, 2, 4, 8)    # seconds; longer in total than the API's 10-second limit window

LEAVE_OUT = "leave it out"
BLACK_OUT = "black out"
STOP = "stop the run"
IMAGES = "separate images"
VIDEO = "video frames"

log = logging.getLogger("moderatorlabs.age_check")
session = requests.Session()  # keeps the connection open between images


class NotChecked(Exception):
    """The API gave no answer, so nothing was let through."""


# The name a program sees as "exception_type" in ComfyUI's execution_error message and history.
NotChecked.__module__ = "moderatorlabs"


class AgeCheck:
    CATEGORY = "image/moderation"
    DESCRIPTION = (
        "Holds back images in which someone looks under the age you set. Place it right after VAE Decode, before "
        "anything that saves or shows the image. Reads realistic faces, not anime. Each checked image is sent to "
        "api.moderatorlabs.com and is not stored there."
    )
    SEARCH_ALIASES = ["underage", "minor", "under 18", "age detection", "age filter", "content moderation",
                      "safety checker"]
    FUNCTION = "check"
    OUTPUT_NODE = True        # so the answer is also reported when ComfyUI reuses an earlier result
    RETURN_TYPES = ("IMAGE", "BOOLEAN", "INT", "STRING")
    RETURN_NAMES = ("images", "underage", "faces", "report")
    OUTPUT_TOOLTIPS = (
        "The images that passed. With black out, all of them, the held ones in black.",
        "True when at least one image, or the clip, was held.",
        "How many faces were read. 0 means that nobody's age was checked.",
        "The API's answers as JSON: an apparent age and a box for each face.",
    )

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE",),
                "min_age": ("INT", {"default": 18, "min": 13, "max": 25, "tooltip":
                    "Anyone who looks younger than this is held. A higher line misses fewer minors and holds more "
                    "young adults."}),
                "if_underage": ([LEAVE_OUT, BLACK_OUT, STOP], {"tooltip":
                    "leave it out: the held image goes no further, so it is not saved, and the others go on. black "
                    "out: a black image takes its place, which keeps the number of images the same. stop the run: "
                    "nothing after this node runs, as if you had pressed Cancel."}),
                "batch_is": ([IMAGES, VIDEO], {"tooltip":
                    "separate images: every image is checked and held on its own. video frames: the batch is one clip, "
                    "held whole when two checked frames in a row look underage."}),
                "check_every": ("INT", {"default": 24, "min": 1, "max": 10000, "tooltip":
                    "For video frames only: check one frame out of this many. Your frame rate means one a second."}),
            },
            "hidden": {"node_id": "UNIQUE_ID"},
        }

    def check(self, images, min_age, if_underage, batch_is, check_every, node_id=None):
        key = read_key()
        # ComfyUI holds typed values to their limits, but not a value that comes from another node.
        if check_every < 1:
            raise NotChecked(f"check_every is {check_every} and must be 1 or more. Nothing was checked, so the run was "
                             "stopped. [bad_setting]")
        if images.ndim != 4 or images.shape[-1] not in (3, 4) or not images.is_floating_point():
            raise NotChecked(f"Age Check needs a batch of color images, and got {tuple(images.shape)} in {images.dtype}. "
                             "Nothing was checked, so the run was stopped. [bad_image]")
        total = images.shape[0]
        video = batch_is == VIDEO
        chosen = list(range(0, total, check_every)) if video else list(range(total))

        checked, held, in_a_row, where = [], [], 0, {}
        for n, i in enumerate(chosen):
            show(node_id, f"Checking {n + 1} of {len(chosen)}")
            answer = ask(to_jpeg(images[i]), min_age, key)
            checked.append({"image": i, **answer})
            if not video:
                if answer["underage"]:
                    held.append(i)
                continue
            in_a_row = in_a_row + 1 if answer["underage"] else 0
            if in_a_row == min(2, len(chosen)):       # a single frame decides alone
                held = list(range(total))
                where = {"held_from_frame": chosen[n + 1 - in_a_row]}
                break                                 # the clip is held: no need to pay for the rest

        faces = sum(len(a["faces"]) for a in checked)
        stopped = bool(held) and if_underage == STOP
        summary = f"Run stopped: someone looks under {min_age}" if stopped else summarise(
            video, total, held, faces, min_age)
        show(node_id, summary)

        if not video:
            where = {"held": held}
        report = {"underage": bool(held), "min_age": min_age, "images": total, **where, "checked": checked}
        if stopped:
            # On every output: when ComfyUI reuses this result in a later run, nothing is cancelled again.
            blocked = ExecutionBlocker(None)
            outputs = (blocked, blocked, blocked, blocked)
            # What the Cancel button does. ComfyUI notices it before the next node, so the answer below is still kept.
            comfy.model_management.interrupt_current_processing()
        else:
            if held:
                images = black_out(images, held) if if_underage == BLACK_OUT else leave_out(images, held)
            outputs = (images, bool(held), faces, json.dumps(report))
        # "ui" goes to the page and to the run's history, where a server finds the answer without another node.
        # "nothing_passed" tells web/age_check.js to clear the pictures that the next nodes still show from an earlier run.
        return {"ui": {"text": [summary], "age_check": [report],
                       "nothing_passed": [isinstance(outputs[0], ExecutionBlocker)]},
                "result": outputs}


def summarise(video, total, held, faces, min_age):
    if held and video:
        return f"Held: someone in the clip looks under {min_age}"
    if held:
        return f"Held {len(held)} of {total}: someone looks under {min_age}"
    if not faces:
        return "Passed, but no face was found to check"
    return f"Passed: {faces} face{'s' if faces > 1 else ''}, none held at {min_age}"


def leave_out(images, held):
    passed = [i for i in range(images.shape[0]) if i not in set(held)]
    # With nothing left to pass on, ComfyUI skips the nodes that wait for the images, without an error.
    return images[passed] if passed else ExecutionBlocker(None)


def black_out(images, held):
    images = images.clone()
    images[held] = 0
    if images.shape[-1] == 4:
        images[held, ..., 3] = 1                      # opaque black, not transparent
    return images


def to_jpeg(image):
    pixels = torch.nan_to_num(image[..., :3].detach().float().cpu()).clamp(0, 1).mul(255).round()
    picture = Image.fromarray(pixels.numpy().astype(np.uint8))
    picture.thumbnail((LONGEST_SIDE, LONGEST_SIDE), Image.LANCZOS)
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=92)
    return out.getvalue()


def is_verdict(answer, min_age):
    """True for a complete answer that agrees with itself. Anything else counts as no answer."""
    faces = answer.get("faces")
    return (isinstance(answer.get("underage"), bool) and isinstance(faces, list)
            and all(isinstance(f, dict) and isinstance(f.get("underage"), bool) for f in faces)
            and answer["underage"] == any(f["underage"] for f in faces)
            and answer.get("min_age") == min_age)


def ask(jpeg, min_age, key):
    """The API's answer for one image. Raises NotChecked when there is none."""
    def sign(request):
        # As "auth" and not as a header, which requests replaces with a password from the user's .netrc file.
        request.headers["Authorization"] = f"Bearer {key}"
        return request

    for wait in (*RETRY_AFTER, None):
        comfy.model_management.throw_exception_if_processing_interrupted()
        try:
            response = session.post(
                API, params={"min_age": min_age}, data=jpeg, timeout=(10, 30), allow_redirects=False,
                auth=sign, headers={"Content-Type": "image/jpeg", "User-Agent": f"comfyui-age-check/{VERSION}"})
        except requests.RequestException as e:
            code, problem = "no_connection", f"api.moderatorlabs.com could not be reached ({type(e).__name__})."
        else:
            answer = read_json(response)
            if response.status_code == 200:
                if is_verdict(answer, min_age):
                    return {k: answer.get(k) for k in ("id", "underage", "faces", "model")}
                raise NotChecked("The API's answer could not be read. The image was not checked, so the run was "
                                 "stopped. [bad_answer]")
            error = answer.get("error") if isinstance(answer.get("error"), dict) else {}
            code = error.get("code") or f"http_{response.status_code}"
            problem = error.get("message") or f"The API answered with status {response.status_code}."
            retry = code == "rate_limited" or response.status_code >= 500
            if code in ("invalid_key", "missing_key"):
                problem += f" Get a key at {GET_KEY}"
            if not retry:
                break
        if wait is None:
            break
        log.info("Age Check: %s Trying again in %s s.", problem, wait)
        pause(wait)
    raise NotChecked(f"{problem} The image was not checked, so the run was stopped. [{code}]")


def read_json(response):
    try:
        answer = response.json()
    except ValueError:
        return {}
    return answer if isinstance(answer, dict) else {}


def pause(seconds):
    """Sleeps, but notices ComfyUI's Cancel button."""
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        comfy.model_management.throw_exception_if_processing_interrupted()
        time.sleep(0.1)


def key_file():
    # ComfyUI never serves a user folder that starts with "__" over HTTP.
    return os.path.join(folder_paths.get_user_directory(), "__moderatorlabs", "key.txt")


def read_key():
    key = os.environ.get(KEY_VARIABLE, "").strip()
    if not key:
        try:
            with open(key_file(), "rb") as f:
                saved = f.read()
            # Windows PowerShell can save text as UTF-16.
            utf16 = saved.startswith((b"\xff\xfe", b"\xfe\xff"))
            key = saved.decode("utf-16" if utf16 else "utf-8-sig", errors="replace").strip()
        except FileNotFoundError:
            pass
    if not key:
        raise NotChecked(
            f"Age Check needs an API key: 2,000 images a month are free, no card. Get one at {GET_KEY} then set the "
            f"{KEY_VARIABLE} environment variable, or save the key in {key_file()} [no_key]")
    if not key.isascii() or any(c.isspace() for c in key):
        raise NotChecked(f"The API key in {KEY_VARIABLE} or {key_file()} has a space or a character "
                         "that keys never have. [invalid_key]")
    return key


def show(node_id, text):
    """Writes a line on the node. Never a reason to fail."""
    try:
        from server import PromptServer
        PromptServer.instance.send_progress_text(text, node_id)
    except Exception:
        log.debug("could not show progress text", exc_info=True)
