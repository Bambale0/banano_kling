"""HappyWan KIE wire contract; media admission and billing belong upstream.

This pure compiler does not fetch files, reserve funds, or submit tasks.
Operational defaults and approved, probed media must be supplied by the
authenticated caller before a production submission.
"""
from __future__ import annotations

import re

HAPPYWAN_MAX_PROMPT_LENGTH = 20_000
HAPPYWAN_SECONDS = range(2, 46)
MODELS = frozenset({"happywan/video", "happywan/video-prime"})
DEFAULT_SCENARIO = "reference"
RATIOS = frozenset({"adaptive", "21:9", "16:9", "4:3", "1:1", "3:4", "9:16"})
RESOLUTIONS = frozenset({"480P", "720P", "1080P"})


def _urls(values, limit):
    if values is None:
        return []
    if not isinstance(values, (list, tuple)) or len(values) > limit:
        raise ValueError("Invalid HappyWan reference count")
    if any(not isinstance(value, str) or not value.strip() for value in values):
        raise ValueError("Invalid HappyWan reference URL")
    return [value.strip() for value in values]


def build_request(*, model, scenario=DEFAULT_SCENARIO, prompt="", images=None,
                  videos=None, audio_refs=None, first_frame=None, last_frame=None,
                  resolution="720P", aspect_ratio="adaptive", duration=5,
                  audio=True, output_format="mp4", return_last_frame=False,
                  nsfw_checker=True, callback_url=None):
    if model not in MODELS:
        raise ValueError("Unknown HappyWan model")
    if scenario not in {"reference", "text", "frames", "edit", "extend"}:
        raise ValueError("Unknown HappyWan scenario")
    if not isinstance(prompt, str) or len(prompt) > HAPPYWAN_MAX_PROMPT_LENGTH:
        raise ValueError("Invalid HappyWan prompt")
    if resolution not in RESOLUTIONS or aspect_ratio not in RATIOS:
        raise ValueError("Invalid HappyWan output settings")
    if type(duration) is not int or (duration != -1 and duration not in HAPPYWAN_SECONDS):
        raise ValueError("Invalid HappyWan duration")
    if output_format not in {"mp4", "mov"} or any(
        type(value) is not bool for value in (audio, return_last_frame, nsfw_checker)
    ):
        raise ValueError("Invalid HappyWan output flags")
    refs = {
        "reference_image_urls": _urls(images, 50),
        "reference_video_urls": _urls(videos, 10),
        "reference_audio_urls": _urls(audio_refs, 10),
    }
    frames = {}
    for key, value in (("first_frame_url", first_frame), ("last_frame_url", last_frame)):
        if value is not None:
            frames[key] = _urls([value], 1)[0]
    has_refs = any(refs.values())
    if frames and has_refs:
        raise ValueError("Frames and references cannot be combined")
    if scenario == "reference" and (not has_refs or frames):
        raise ValueError("Reference mode requires reference media")
    if scenario == "text" and (not prompt.strip() or frames or has_refs):
        raise ValueError("Text mode requires only a prompt")
    if scenario == "frames" and (not frames or has_refs):
        raise ValueError("Frame mode requires keyframe media")
    if scenario in {"edit", "extend"}:
        if len(refs["reference_video_urls"]) != 1 or frames or aspect_ratio != "adaptive":
            raise ValueError("Edit/extend requires one video and adaptive aspect ratio")
        if scenario == "edit" and duration != -1:
            raise ValueError("Edit requires automatic duration")
    if scenario in {"edit", "extend"} and not prompt.strip():
        raise ValueError("Edit/extend requires an instruction")
    for match in re.finditer(r"\b(Image|Video|Audio)([0-9]+)\b", prompt, re.IGNORECASE):
        field = f"reference_{match.group(1).lower()}_urls"
        if not 1 <= int(match.group(2)) <= len(refs[field]):
            raise ValueError("Prompt refers to missing reference media")
    wire = {
        "prompt": prompt.strip(),
        "reference_task_type": "auto" if scenario in {"text", "frames"} else scenario,
        "resolution": resolution,
        "aspect_ratio": aspect_ratio,
        "duration": duration,
        "audio": audio,
        "output_format": output_format,
        "return_last_frame": return_last_frame,
        "nsfw_checker": nsfw_checker,
        **frames,
        **{key: values for key, values in refs.items() if values},
    }
    payload = {"model": model, "input": wire}
    if callback_url:
        payload["callBackUrl"] = callback_url
    return payload
