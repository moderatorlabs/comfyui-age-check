# Age Check for ComfyUI: under-18 detection for generated images and video

A node that holds back an image or a video clip in which someone looks under 18, or under the age you set. It is made for ComfyUI running behind a website, an app or a bot: the image is checked after it is generated and before it is saved. It looks at age only, so run it beside your NSFW filter.

![Three photos go into the Age Check node, and Save Image gets two: the one with someone who looks under 18 is left out](node.png)

It works by facial age estimation: the [Moderator Labs API](https://moderatorlabs.com) finds every face, gives each an apparent age, and the node holds the image when one is under your line. Each checked image is sent to that API, and the node needs a key: 2,000 images a month are free, no card. The [guide on our site](https://moderatorlabs.com/comfyui) adds RunPod, prices and common questions.

## Install

In ComfyUI Manager, search for **age check** and pick the node by Moderator Labs. It is also in the [Comfy Registry](https://registry.comfy.org/nodes/moderatorlabs-age-check):

```bash
comfy node install moderatorlabs-age-check
```

Or straight from GitHub, in ComfyUI's `custom_nodes` folder:

```bash
git clone https://github.com/moderatorlabs/comfyui-age-check
```

Then get a key on your [account page](https://moderatorlabs.com/login?utm_source=comfyui) and give it to ComfyUI in one of two ways:

- **Environment variable**, for servers and containers: `MODERATOR_LABS_KEY=...`, set before ComfyUI starts.
- **File**, for a desktop install: save the key as `user/__moderatorlabs/key.txt` in your ComfyUI folder.

The key is not a field on the node, because ComfyUI writes the whole workflow, fields included, into every PNG it saves.

## Use

Place **Age Check** right after **VAE Decode** and connect its `images` output to the node that saves. Anything connected before it is not checked, preview nodes included. Two workflows are in ComfyUI's template browser, under this node's name.

| Setting | What it does |
| --- | --- |
| `min_age` | Anyone who looks younger is held. From 13 to 25, 18 by default. |
| `if_underage` | `leave it out`: the held image goes no further, so it is not saved, and the others go on. `black out`: a black image takes its place, which keeps the number of images the same. `stop the run`: nothing after the node runs, as if you had pressed Cancel. |
| `batch_is` | `separate images`: each image is checked and held on its own. `video frames`: the batch is one clip, held whole. |
| `check_every` | For video frames: check one frame out of this many. With your frame rate here, that is one a second. The frames in between are not checked. |

| Output | What it holds |
| --- | --- |
| `images` | The images that passed. With `black out`, all of them, the held ones in black |
| `underage` | `true` when an image or the clip was held |
| `faces` | How many faces were read |
| `report` | The API's answers as JSON, with an apparent age and a box for each face. For a held clip, `held_from_frame` is the first of the two frames. |

### Video

A clip is held when two checked frames in a row look underage, so one misread frame does not hold it. A 5-second clip at 24 frames a second, with `check_every` at 24, is 5 images. The check ends as soon as the clip is held.

### On a server

A held image is missing from the run's output, so a server cannot show it by mistake. The node's answer is in the run's history, under `age_check`:

```python
import json, time, requests

COMFY = "http://127.0.0.1:8188"
# your workflow, exported from ComfyUI in API format
workflow = json.load(open("workflow_api.json"))

job = requests.post(f"{COMFY}/prompt",
                    json={"prompt": workflow}).json()["prompt_id"]
while not (done := requests.get(f"{COMFY}/history/{job}").json()):
    time.sleep(0.5)

outputs = done[job]["outputs"].values()
checks = [out["age_check"][0] for out in outputs if "age_check" in out]
saved = [image["filename"] for out in outputs
         for image in out.get("images", []) if image["type"] == "output"]

if checks and saved:
    print("show", saved)
elif any(check["underage"] for check in checks):
    print("held: someone looks under the line")
else:
    print("nothing to show: ComfyUI reported an error")
```

Holding an image is not an error. ComfyUI reports one only when an image could not be checked: `exception_type` is `moderatorlabs.NotChecked`, and the message ends with a code, such as `[invalid_key]`. An image that could not be checked is never let through, whatever `if_underage` says. When the API is busy or out of reach, the node first tries again four times, with 15 seconds of waiting in all.

## What it does not do

- It is built for realistic faces, not anime or drawings.
- An image without a visible face passes, with `faces` at 0. Use that output if you want to hold those too.
- It is age estimation, not age verification: an apparent age is how old a face looks, not proof of age.

## Your images

Each checked image is sent as a JPEG to servers in Oregon, US, and stays in memory only while it is checked. A fingerprint of the file (its SHA-256 hash) is kept with the answer: see the [privacy policy](https://moderatorlabs.com/privacy).

## Tests

```bash
python tests/test_age_check.py
```

They run against a pretend API on your computer, so they need no key.

## License

The code is under the [MIT license](LICENSE). Use of the API is under its [terms](https://moderatorlabs.com/terms) and [acceptable use policy](https://moderatorlabs.com/acceptable-use). Questions: hello@moderatorlabs.com
