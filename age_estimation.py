"""Age Estimation: how old each face looks, and where it is.

Each image is sent to https://api.moderatorlabs.com/v1/check as a JPEG. This node measures and holds nothing back: that
is what Age Check does.
"""
import json

import numpy as np
import torch
from PIL import ImageDraw, ImageFont

from .api import bad_answer, check_inputs, is_box, read_faces, read_key, show, to_picture

NAME = "Age Estimation"
NO_AGE = -1                   # 0 is an age: a newborn's
WHITE, INK = (255, 255, 255), (22, 20, 15)


class AgeEstimation:
    CATEGORY = "image/detection"
    DESCRIPTION = (
        "Estimates how old each face looks, in years, and gives a box around it. It holds nothing back: to keep images "
        "in which someone looks too young out of your results, use Age Check. Reads realistic faces, not anime. Each "
        "image is sent to api.moderatorlabs.com and is not stored there."
    )
    SEARCH_ALIASES = ["age estimation", "age detection", "face age", "apparent age", "how old", "face detection",
                      "face box", "bounding box", "bbox"]
    FUNCTION = "estimate"
    OUTPUT_NODE = True        # so the ages are shown on the node even when nothing is connected after it
    RETURN_TYPES = ("IMAGE", "STRING", "INT", "INT", "INT", "BOUNDING_BOX", "STRING")
    RETURN_NAMES = ("marked_images", "ages", "youngest", "oldest", "faces", "bboxes", "report")
    OUTPUT_TOOLTIPS = (
        "Your images with a box and an age drawn on each face.",
        "The ages from left to right, such as 38, 4, 34. One line for each image; ? for a face without an age.",
        "The lowest age in the batch, or -1 when no age was read.",
        "The highest age in the batch, or -1 when no age was read.",
        "How many faces were found.",
        "The face boxes in ComfyUI's own format, for nodes such as Draw BBoxes and Crop By Bounding Boxes.",
        "Everything as JSON: each face's apparent age and its box as left, top, width and height in pixels.",
    )

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE",),
                "check_every": ("INT", {"default": 1, "min": 1, "max": 10000, "tooltip":
                    "Read one image out of this many. 1 reads them all. For the frames of a video, your frame rate "
                    "means one a second. Each image read counts as one on your plan."}),
            },
            "hidden": {"node_id": "UNIQUE_ID"},
        }

    def estimate(self, images, check_every, node_id=None):
        key = read_key(NAME)
        check_inputs(NAME, images, check_every)
        total, height, width = images.shape[:3]
        chosen = range(0, total, check_every)

        marked = images[..., :3].clone()
        checked, bboxes = [], [[] for _ in range(total)]
        for n, i in enumerate(chosen):
            show(node_id, f"Reading {n + 1} of {len(chosen)}")
            # The line only decides the API's own yes or no, which this node leaves out. The ages are the same at any.
            answer = read_faces(images[i], 18, key, NAME)
            faces = [tidy(face, width, height) for face in answer["faces"]]
            checked.append({"image": i, "id": answer["id"], "faces": faces, "model": answer["model"]})
            bboxes[i] = [dict(zip(("x", "y", "width", "height"), f["box"]), label=label(f)) for f in faces]
            if faces:
                marked[i] = mark(images[i], faces).to(marked)

        ages = [f["apparent_age"] for c in checked for f in c["faces"] if f["apparent_age"] is not None]
        count = sum(len(c["faces"]) for c in checked)
        youngest, oldest = (min(ages), max(ages)) if ages else (NO_AGE, NO_AGE)
        lines = "\n".join(", ".join(label(f) for f in c["faces"]) for c in checked)
        summary = summarise(checked, count, youngest, oldest)
        show(node_id, summary)

        report = {"images": total, "faces": count, "youngest": youngest, "oldest": oldest, "checked": checked}
        return {"ui": {"text": [summary], "age_estimation": [report]},
                "result": (marked, lines, youngest, oldest, count, bboxes, json.dumps(report))}


def tidy(face, width, height):
    """The age and the box of one face, the box held inside the image."""
    age, box = face.get("apparent_age"), face.get("box")
    if not is_box(box) or not (age is None or type(age) is int):
        raise bad_answer()
    left, top = min(max(box[0], 0), width - 1), min(max(box[1], 0), height - 1)
    right, bottom = min(max(box[0] + box[2], left + 1), width), min(max(box[1] + box[3], top + 1), height)
    return {"apparent_age": age, "box": [left, top, right - left, bottom - top]}


def label(face):
    return "?" if face["apparent_age"] is None else str(face["apparent_age"])


def summarise(checked, count, youngest, oldest):
    if not count:
        return "No face was found"
    if len(checked) == 1 and count <= 6:
        return f"{count} face{'s' if count > 1 else ''}: {', '.join(label(f) for f in checked[0]['faces'])}"
    if youngest == NO_AGE:
        return f"{count} faces, no age read"
    return f"{count} faces: {youngest} to {oldest}"


def mark(image, faces):
    picture = to_picture(image)
    pen = ImageDraw.Draw(picture)
    size = max(14, picture.width // 32)
    font = ImageFont.load_default(size)
    pad, line = size // 3, max(2, size // 8)
    for face in faces:
        x, y, w, h = face["box"]
        pen.rectangle([x - line, y - line, x + w + line, y + h + line], outline=INK, width=line)  # seen on white too
        pen.rectangle([x, y, x + w, y + h], outline=WHITE, width=line)
    for face in faces:                                # after every box, so none is drawn over an age
        x, y, *_ = face["box"]
        left, top, right, bottom = pen.textbbox((0, 0), label(face), font=font)
        wide, tall = right - left + 2 * pad, bottom - top + 2 * pad
        x = min(max(x, 0), max(picture.width - wide, 0))
        y = y - tall if y >= tall else y              # above the face, or inside its box at the top of the image
        pen.rectangle([x, y, x + wide, y + tall], fill=WHITE)
        pen.text((x + pad - left, y + pad - top), label(face), fill=INK, font=font)
    return torch.from_numpy(np.asarray(picture).astype(np.float32) / 255)
