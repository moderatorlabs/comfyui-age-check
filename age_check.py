"""Age Check: holds back images in which someone looks under the age you set.

Each checked image is sent to https://api.moderatorlabs.com/v1/check as a JPEG. Holding an image is a normal result, not
an error. The node raises only when an image could not be checked, so that it is never let through.
"""
import json

import comfy.model_management
from comfy_execution.graph import ExecutionBlocker

from .api import check_inputs, read_faces, read_key, show

NAME = "Age Check"
LEAVE_OUT = "leave it out"
BLACK_OUT = "black out"
STOP = "stop the run"
IMAGES = "separate images"
VIDEO = "video frames"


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
        key = read_key(NAME)
        check_inputs(NAME, images, check_every)
        total = images.shape[0]
        video = batch_is == VIDEO
        chosen = list(range(0, total, check_every)) if video else list(range(total))

        checked, held, in_a_row, where = [], [], 0, {}
        for n, i in enumerate(chosen):
            show(node_id, f"Checking {n + 1} of {len(chosen)}")
            answer = read_faces(images[i], min_age, key, NAME)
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
