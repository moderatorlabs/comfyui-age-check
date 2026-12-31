# Age Check and Age Estimation for ComfyUI

Two nodes that read how old people look in an image:

- **Age Check** holds back an image or a video clip in which someone looks under 18, or under the age you set. It is made for ComfyUI running behind a website, an app or a bot: the image is checked after it is generated and before it is saved. It looks at age only, so run it beside your NSFW filter.
- **[Age Estimation](#age-estimation)** gives the age of each face and a box around it, and holds nothing back.

![Three photos go into the Age Check node, and Save Image gets two: the one with someone who looks under 18 is left out](node.png)

Both work by facial age estimation: the [Moderator Labs API](https://moderatorlabs.com) finds every face and gives each an apparent age. Age Check holds the image when one is under your line. Each checked image is sent to that API, and the nodes need a key: 2,000 images a month are free, no card. The [guide on our site](https://moderatorlabs.com/comfyui) adds RunPod, prices and common questions.

## Install

In ComfyUI Manager, search for **age check** and pick the node by Moderator Labs. It is also in the [Comfy Registry](https://registry.comfy.org/nodes/moderatorlabs-age-check):

```bash
comfy node install moderatorlabs-age-check
```

Or straight from GitHub, in ComfyUI's `custom_nodes` folder:

```bash
git clone https://github.com/moderatorlabs/comfyui-age-check
```

Then get a key on your [account page](https://moderatorlabs.com/login?utm_source=comfyui) and save it as `user/__moderatorlabs/key.txt` in your ComfyUI folder. From that folder, on macOS and Linux:

```bash
mkdir -p user/__moderatorlabs
echo "YOUR_KEY" > user/__moderatorlabs/key.txt
```

In a container, write that file when it starts: [the line for RunPod](https://moderatorlabs.com/comfyui#server) does it from an environment variable of the endpoint. Until a key is saved, the node's error message gives the full path.

The key is not a field on the node, because ComfyUI writes the whole workflow, fields included, into every PNG it saves. Since version 1.1.0 it is read from this file only. If you set it as an environment variable for an earlier version, save it in the file.

## Age Check

Place **Age Check** right after **VAE Decode** and connect its `images` output to the node that saves. Anything connected before it is not checked, preview nodes included. Three workflows are in ComfyUI's template browser, under this node's name: two with Age Check, one with Age Estimation.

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

A held image is missing from the run's output, so a server cannot show it by mistake. The node's answer is in the run's history, under `age_check`: [a short Python example](https://moderatorlabs.com/comfyui#server) reads it.

Holding an image is not an error. ComfyUI reports one only when an image could not be checked: `exception_type` is `moderatorlabs.NotChecked`, and the message ends with a code, such as `[invalid_key]`. An image that could not be checked is never let through, whatever `if_underage` says. When the API is busy or out of reach, the node first tries again four times, with 15 seconds of waiting in all.

## Age Estimation

![A family photo goes into the Age Estimation node, and Preview Image shows it with a box and an age on each face: 38, 4 and 34](age_estimation.png)

Connect any images. The ages also appear on the node after each run.

| Output | What it holds |
| --- | --- |
| `marked_images` | Your images with a box and an age drawn on each face |
| `ages` | The ages from left to right, such as `38, 4, 34`, with one line for each image. `?` is a face without an age. |
| `youngest`, `oldest` | The lowest and the highest age in the batch, or `-1` when no age was read |
| `faces` | How many faces were found |
| `bboxes` | The face boxes in ComfyUI's own format. **Draw BBoxes** draws them; **Crop By Bounding Boxes** makes one crop for each image, around all its faces. |
| `report` | Everything as JSON: each face's `apparent_age` and its `box` as left, top, width and height in pixels |

`check_every` reads one image out of that many, for the frames of a video. Each image read counts as one on your plan.

The age is how old a face looks, not the person's real age. On 7,591 photos of the APPA-REAL set, it is 2.5 years on average from the age that about 34 people gave each person. A server finds the report in the run's history, under `age_estimation`.

## What they do not do

- They are built for realistic faces, not anime or drawings.
- Age Check passes an image without a visible face, with `faces` at 0. Use that output if you want to hold those too.
- They do age estimation, not age verification: an apparent age is how old a face looks, not proof of age.
- They read age only, not gender, expression or who someone is.
- Now and then something else, such as a hand, is read as a face.

## Your images

Each checked image is sent as a JPEG to servers in Oregon, US, and stays in memory only while it is checked. A fingerprint of the file (its SHA-256 hash) is kept with the answer: see the [privacy policy](https://moderatorlabs.com/privacy).

## Tests

```bash
python tests/test_age_check.py
```

They run against a pretend API on your computer, so they need no key.

## License

The code is under the [MIT license](LICENSE). Use of the API is under its [terms](https://moderatorlabs.com/terms) and [acceptable use policy](https://moderatorlabs.com/acceptable-use). Questions: hello@moderatorlabs.com
