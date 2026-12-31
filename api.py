"""What both nodes share: the API key, the call to https://api.moderatorlabs.com/v1/check, and the reading of its answer."""
import io
import logging
import os
import time

import numpy as np
import requests
import torch
from PIL import Image

import comfy.model_management
import folder_paths

VERSION = "1.1.0"
API = "https://api.moderatorlabs.com/v1/check"
GET_KEY = "https://moderatorlabs.com/login?utm_source=comfyui"
LONGEST_SIDE = 2048           # the API shrinks larger images to this before it reads them
RETRY_AFTER = (1, 2, 4, 8)    # seconds; longer in total than the API's 10-second limit window

log = logging.getLogger("moderatorlabs.age_check")
session = requests.Session()  # keeps the connection open between images


class NotChecked(Exception):
    """The API gave no answer, so nothing was let through."""


# The name a program sees as "exception_type" in ComfyUI's execution_error message and history.
NotChecked.__module__ = "moderatorlabs"


def check_inputs(node, images, check_every):
    # ComfyUI holds typed values to their limits, but not a value that comes from another node.
    if check_every < 1:
        raise NotChecked(f"check_every is {check_every} and must be 1 or more. Nothing was checked, so the run was "
                         "stopped. [bad_setting]")
    if images.ndim != 4 or images.shape[-1] not in (3, 4) or not images.is_floating_point():
        raise NotChecked(f"{node} needs a batch of color images, and got {tuple(images.shape)} in {images.dtype}. "
                         "Nothing was checked, so the run was stopped. [bad_image]")


def read_faces(image, min_age, key, node):
    """The API's answer for one image, with each box in the pixels of that image."""
    picture = to_picture(image)
    width, height = picture.size
    picture.thumbnail((LONGEST_SIDE, LONGEST_SIDE), Image.LANCZOS)
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=92)
    answer = ask(out.getvalue(), min_age, key, node)
    if picture.size != (width, height):
        across, down = width / picture.width, height / picture.height
        for face in answer["faces"]:
            if is_box(face.get("box")):
                x, y, w, h = face["box"]
                face["box"] = [round(x * across), round(y * down), round(w * across), round(h * down)]
    return answer


def to_picture(image):
    pixels = torch.nan_to_num(image[..., :3].detach().float().cpu()).clamp(0, 1).mul(255).round()
    return Image.fromarray(pixels.numpy().astype(np.uint8))


def is_box(box):
    return isinstance(box, list) and len(box) == 4 and all(type(v) in (int, float) for v in box)


def is_verdict(answer, min_age):
    """True for a complete answer that agrees with itself. Anything else counts as no answer."""
    faces = answer.get("faces")
    return (isinstance(answer.get("underage"), bool) and isinstance(faces, list)
            and all(isinstance(f, dict) and isinstance(f.get("underage"), bool) for f in faces)
            and answer["underage"] == any(f["underage"] for f in faces)
            and answer.get("min_age") == min_age)


def ask(jpeg, min_age, key, node):
    """The API's answer for one JPEG. Raises NotChecked when there is none."""
    def sign(request):
        # As "auth" and not as a header, which requests replaces with a password from the user's .netrc file.
        request.headers["Authorization"] = f"Bearer {key}"
        return request

    for wait in (*RETRY_AFTER, None):
        comfy.model_management.throw_exception_if_processing_interrupted()
        try:
            response = session.post(
                API, params={"min_age": min_age}, data=jpeg, timeout=(10, 30), allow_redirects=False, auth=sign,
                headers={"Content-Type": "image/jpeg", "User-Agent": f"comfyui-age-check/{VERSION} ({node})"})
        except requests.RequestException as e:
            code, problem = "no_connection", f"api.moderatorlabs.com could not be reached ({type(e).__name__})."
        else:
            answer = read_json(response)
            if response.status_code == 200:
                if is_verdict(answer, min_age):
                    return {k: answer.get(k) for k in ("id", "underage", "faces", "model")}
                raise bad_answer()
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
        log.info("%s: %s Trying again in %s s.", node, problem, wait)
        pause(wait)
    raise NotChecked(f"{problem} The image was not checked, so the run was stopped. [{code}]")


def bad_answer():
    return NotChecked("The API's answer could not be read. The image was not checked, so the run was stopped. "
                      "[bad_answer]")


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


def read_key(node):
    key = ""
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
            f"{node} needs an API key: 2,000 images a month are free, no card. Get one at {GET_KEY} then save it in "
            f"{key_file()} (since version 1.1.0 the key is read from this file only, not from an environment "
            "variable) [no_key]")
    if not key.isascii() or any(c.isspace() for c in key):
        raise NotChecked(f"The API key in {key_file()} has a space or a character that keys never have. [invalid_key]")
    return key


def show(node_id, text):
    """Writes a line on the node. Never a reason to fail."""
    try:
        from server import PromptServer
        PromptServer.instance.send_progress_text(text, node_id)
    except Exception:
        log.debug("could not show progress text", exc_info=True)
