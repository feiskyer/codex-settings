#!/usr/bin/env python3
"""Generate or edit images with Gemini image models via Nanobanana."""

import argparse
import json
import mimetypes
import os
import re
import sys
import uuid
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
from google import genai
from google.genai import types
from PIL import Image, ImageOps

ASPECT_RATIO_MAP = {
    "1024x1024": "1:1",
    "832x1248": "2:3",
    "1248x832": "3:2",
    "864x1184": "3:4",
    "1184x864": "4:3",
    "896x1152": "4:5",
    "1152x896": "5:4",
    "768x1344": "9:16",
    "1344x768": "16:9",
    "1536x672": "21:9",
}

SUPPORTED_ASPECT_RATIOS = [
    "1:1",
    "1:4",
    "1:8",
    "2:3",
    "3:2",
    "3:4",
    "4:1",
    "4:3",
    "4:5",
    "5:4",
    "8:1",
    "9:16",
    "16:9",
    "21:9",
]

NANO_BANANA_3 = "gemini-nano-banana-3"
SUPPORTED_MODELS = [
    NANO_BANANA_3,
    "gemini-nano-banana-2.1",
    "gemini-3.1-flash-image",
    "gemini-3-pro-image",
    "gemini-2.5-flash-image",
]

VISUAL_SEARCH_MODELS = {
    NANO_BANANA_3,
    "gemini-nano-banana-2.1",
    "gemini-3.1-flash-image",
}
SUPPORTED_RESOLUTIONS = ["512px", "1K", "2K", "4K", "8K"]


def get_client():
    """Initialize the Gemini client after CLI arguments have been parsed."""
    load_dotenv(Path.home() / ".nanobanana.env")
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "GEMINI_API_KEY is required. Set it in ~/.nanobanana.env or export it."
        )
    return genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Generate or edit images using Google Gemini API"
    )
    parser.add_argument(
        "--prompt",
        type=str,
        help="Prompt for image generation or editing (omit for direct upscaling)",
    )
    parser.add_argument(
        "--output",
        type=str,
        help="Output filename (default: nanobanana-<UUID>.png; .svg for SVG layering)",
    )
    parser.add_argument(
        "--input",
        dest="input_files",
        type=str,
        nargs="*",
        help="Input image files for editing or multi-reference composition",
    )
    parser.add_argument(
        "--mask",
        help="Binary PNG: white edits, black preserves the first --input image.",
    )
    parser.add_argument(
        "--video", help="Reference a local video or a public YouTube URL."
    )
    parser.add_argument(
        "--history",
        help="Read/update local Nano Banana 3 conversation JSON for multi-turn edits.",
    )
    parser.add_argument(
        "--task",
        choices=["upscale", "svg-layering"],
        help="Directly upscale existing images or generate an editable SVG plus PNG preview.",
    )
    parser.add_argument(
        "--background",
        choices=["auto", "transparent", "opaque"],
        help="Set native alpha behavior (Nano Banana 3). Use PNG for transparency.",
    )
    parser.add_argument(
        "--aspect-ratio",
        type=str,
        choices=SUPPORTED_ASPECT_RATIOS,
        default=None,
        help="Aspect ratio of the generated image. If omitted, Gemini chooses automatically.",
    )
    parser.add_argument(
        "--size",
        type=str,
        choices=list(ASPECT_RATIO_MAP.keys()),
        default=None,
        help="Deprecated alias for aspect ratio using legacy size presets.",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=NANO_BANANA_3,
        choices=SUPPORTED_MODELS,
        help="Model to use for image generation (default: %(default)s)",
    )
    parser.add_argument(
        "--resolution",
        type=str,
        help="512px, 1K (default), 2K (upscale default), 4K, 8K, or WIDTHxHEIGHT.",
    )
    search = parser.add_mutually_exclusive_group()
    search.add_argument(
        "--disable-google-search",
        action="store_true",
        help="Disable Google Search grounding (enabled by default).",
    )
    search.add_argument(
        "--search-type",
        choices=["web", "image", "both"],
        help="Select factual web grounding, visual grounding, or both.",
    )
    parser.add_argument(
        "--disable-thinking",
        action="store_true",
        help="Reduce or disable thinking where the model family supports it.",
    )
    parser.add_argument(
        "--thinking-level",
        type=str,
        default="high",
        choices=["minimal", "low", "medium", "high"],
        help="Thinking level for Gemini 3 image models (default: high).",
    )
    parser.add_argument(
        "--exclude-thoughts",
        action="store_true",
        help="Do not include thought summaries in stdout or saved text output.",
    )
    parser.add_argument(
        "--text-output",
        type=str,
        default=None,
        help="Optional path to save response text and thought summaries.",
    )
    parser.add_argument(
        "--metadata-output",
        type=str,
        default=None,
        help="Optional path to save structured metadata about the run.",
    )
    args = parser.parse_args(argv)
    upscale = args.task == "upscale"
    svg = args.task == "svg-layering"
    args.resolution = args.resolution or ("2K" if upscale else "1K")
    args.output = args.output or f"nanobanana-{uuid.uuid4()}.{'svg' if svg else 'png'}"
    custom_size = re.fullmatch(r"[1-9][0-9]*x[1-9][0-9]*", args.resolution)
    if not custom_size and args.resolution not in SUPPORTED_RESOLUTIONS:
        parser.error("--resolution must be a preset or WIDTHxHEIGHT")
    if args.model != NANO_BANANA_3 and (
        args.background
        or args.mask
        or args.task
        or args.history
        or custom_size
        or args.resolution == "8K"
    ):
        parser.error(
            "background, mask, tasks, history, custom dimensions and 8K require Nano Banana 3"
        )
    if custom_size and resolve_aspect_ratio(args):
        parser.error(
            "custom dimensions cannot be combined with --aspect-ratio or --size"
        )
    if args.resolution == "512px" and args.model != "gemini-3.1-flash-image":
        parser.error("512px requires --model gemini-3.1-flash-image")
    if args.model == NANO_BANANA_3 and args.thinking_level == "low":
        parser.error("Nano Banana 3 supports minimal, medium, or high thinking")
    if upscale:
        if not args.input_files or args.prompt is not None or args.video or args.mask:
            parser.error(
                "upscale needs image inputs only: use --input without --prompt, --mask or --video"
            )
        if (
            resolve_aspect_ratio(args)
            or args.background
            or args.resolution not in ("2K", "4K", "8K")
        ):
            parser.error("upscale preserves shape and background; choose 2K, 4K or 8K")
    elif not args.prompt:
        parser.error("--prompt is required unless --task upscale is used")
    if args.task and args.search_type:
        parser.error("search tools cannot be used with --task")
    if args.task and args.history:
        parser.error(
            "--history is for conversational generation/editing, not direct image tasks"
        )
    if args.mask and (not args.input_files or args.task):
        parser.error("--mask needs a base image as the first --input and no --task")
    suffix = Path(args.output).suffix.lower()
    if (svg and suffix not in (".svg", ".png")) or (not svg and suffix == ".svg"):
        parser.error("use --task svg-layering with a .svg or .png output")
    if args.background == "transparent" and not svg and suffix != ".png":
        parser.error("use a .png output to preserve transparency")
    if (
        args.video or args.search_type in ("image", "both")
    ) and args.model not in VISUAL_SEARCH_MODELS:
        parser.error(
            "video references and image search require Nano Banana 3, 2.1, or 3.1 Flash"
        )
    if args.model == "gemini-2.5-flash-image" and (
        args.resolution != "1K" or args.search_type
    ):
        parser.error(
            "2.5 Flash Image has fixed resolution and does not support search grounding"
        )
    return args


def resolve_aspect_ratio(args):
    if args.aspect_ratio:
        return args.aspect_ratio
    if args.size:
        return ASPECT_RATIO_MAP[args.size]
    return None


def build_thinking_config(args):
    return types.ThinkingConfig(
        include_thoughts=not (args.disable_thinking or args.exclude_thoughts),
        thinking_level="minimal" if args.disable_thinking else args.thinking_level,
    )


def ensure_parent_dir(path_str):
    if not path_str:
        return
    Path(path_str).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)


def save_text_output(path_str, text_parts, thought_parts):
    if not path_str:
        return

    ensure_parent_dir(path_str)
    lines = []
    if text_parts:
        lines.append("# Response Text")
        lines.append("")
        lines.extend(text_parts)
        lines.append("")
    if thought_parts:
        lines.append("# Thought Summaries")
        lines.append("")
        lines.extend(thought_parts)
        lines.append("")

    Path(path_str).write_text("\n".join(lines).strip() + "\n", encoding="utf-8")


def save_metadata_output(path_str, payload):
    if not path_str:
        return

    ensure_parent_dir(path_str)
    Path(path_str).write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def save_image_parts(parts, output_path, svg=False):
    output_path = Path(output_path).expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    saved_paths = []
    image_index = 0
    for part in parts:
        if part.thought or part.inline_data is None or not part.inline_data.data:
            continue

        if part.inline_data.mime_type == "image/svg+xml":
            target_path = output_path.with_suffix(".svg")
            target_path.write_bytes(part.inline_data.data)
            saved_paths.append(str(target_path))
            continue

        image_index += 1
        raster_path = output_path.with_suffix(".png") if svg else output_path
        target_path = raster_path
        if image_index > 1:
            target_path = raster_path.with_name(
                f"{raster_path.stem}-{image_index}{raster_path.suffix}"
            )

        with Image.open(BytesIO(part.inline_data.data)) as image:
            if image.format == Image.registered_extensions().get(
                target_path.suffix.lower()
            ):
                # Preserve original bytes, including alpha and embedded content credentials.
                target_path.write_bytes(part.inline_data.data)
            else:
                image.save(target_path)
        saved_paths.append(str(target_path))

    return saved_paths


def masked_part(image, role):
    # A normalized lossless PNG keeps masks binary and preserves reference alpha.
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    part = types.Part.from_bytes(data=buffer.getvalue(), mime_type="image/png")
    part.image_metadata = types.ImageMetadata(reference_type=role)
    return part


def patch_count(w, h):
    return ((w + 31) // 32) * ((h + 31) // 32)


def load_input_parts(args):
    paths = args.input_files or []
    if len(paths) + bool(args.mask) > 14:
        raise ValueError(
            "Nanobanana supports at most 14 input images, including the mask."
        )
    parts = []
    for index, img_path in enumerate(paths):
        path = Path(img_path).expanduser()
        if not path.is_file():
            raise FileNotFoundError(f"Input image not found: {path}")
        with Image.open(path) as image:
            if index == 0 and args.mask:
                base = ImageOps.exif_transpose(image).convert("RGBA")
                if base.getchannel("A").getextrema()[0] != 255:
                    raise ValueError("Masked editing requires an opaque base image")
                with Image.open(Path(args.mask).expanduser()) as mask:
                    if mask.format != "PNG" or mask.size != base.size:
                        raise ValueError(
                            "Mask must be a PNG matching the oriented base image dimensions"
                        )
                    colors = mask.convert("RGBA").getcolors(2) or []
                    values = {color for _, color in colors}
                    if (255, 255, 255, 255) not in values or values - {
                        (0, 0, 0, 255),
                        (255, 255, 255, 255),
                    }:
                        raise ValueError(
                            "Mask must be opaque black/white with at least one white pixel"
                        )
                    parts.extend(
                        [
                            masked_part(base.convert("RGB"), "BASE_IMAGE"),
                            masked_part(mask.convert("L"), "MASK"),
                        ]
                    )
            else:
                if args.task == "upscale":
                    w, h = image.size
                    if (
                        min(w, h) < 16
                        or max(w, h) > 16384
                        or w * h > 8192**2
                        or max(w, h) > 8 * min(w, h)
                    ):
                        raise ValueError(
                            f"Input outside upscale dimension limits: {w}x{h}"
                        )
                    if (
                        args.resolution == "8K"
                        and patch_count(w, h) <= 2048
                        and max(w, h) < 4096
                    ):
                        raise ValueError(
                            "8K upscaling needs a 2K-tier input; upscale to 2K first"
                        )
                if image.format in ("JPEG", "PNG", "WEBP"):
                    image.verify()
                    parts.append(
                        types.Part.from_bytes(
                            data=path.read_bytes(), mime_type=Image.MIME[image.format]
                        )
                    )
                else:
                    # Keep support for other Pillow-readable reference formats.
                    buffer = BytesIO()
                    image.convert("RGBA").save(buffer, format="PNG")
                    parts.append(
                        types.Part.from_bytes(
                            data=buffer.getvalue(), mime_type="image/png"
                        )
                    )
    if args.video:
        url = urlsplit(args.video)
        if url.scheme:
            if url.scheme != "https" or url.hostname not in {
                "youtube.com",
                "www.youtube.com",
                "m.youtube.com",
                "youtu.be",
            }:
                raise ValueError(
                    "--video accepts a local video or a public HTTPS YouTube URL"
                )
            parts.append(
                types.Part.from_uri(file_uri=args.video, mime_type="video/mp4")
            )
        else:
            path = Path(args.video).expanduser()
            mime = mimetypes.guess_type(path.name)[0] or ""
            if not mime.startswith("video/"):
                raise ValueError(f"Unrecognized video format: {path}")
            parts.append(types.Part.from_bytes(data=path.read_bytes(), mime_type=mime))
    return parts


def run(args, client=None):
    """Execute one generation or editing request and return saved image paths."""
    aspect_ratio = resolve_aspect_ratio(args)

    parts = load_input_parts(args)
    if args.prompt:
        prompt = types.Part.from_text(text=args.prompt)
        if args.mask or args.video:
            parts.append(prompt)
        else:
            parts.insert(0, prompt)
    contents = []
    if args.history:
        history = Path(args.history).expanduser()
        if history.exists():
            previous = json.loads(history.read_text(encoding="utf-8"))
            if previous["model"] != args.model:
                raise ValueError(
                    "History model must match --model; use another history file"
                )
            contents.extend(
                types.Content.model_validate(turn) for turn in previous["contents"]
            )
    contents.append(types.Content(role="user", parts=parts))

    legacy_flash = args.model == "gemini-2.5-flash-image"
    search_enabled = not (args.disable_google_search or args.task or legacy_flash)
    use_thinking = args.task != "upscale" and not legacy_flash
    print(f"Model: {args.model}")
    print(f"Resolution: {args.resolution}")
    print("Google Search grounding: " + ("enabled" if search_enabled else "disabled"))
    if aspect_ratio:
        print(f"Aspect ratio: {aspect_ratio}")
    else:
        print("Aspect ratio: auto")

    config_kwargs = {
        "response_modalities": ["IMAGE"]
        if args.task == "upscale"
        else ["TEXT", "IMAGE"]
    }
    if use_thinking:
        config_kwargs["thinking_config"] = build_thinking_config(args)
    if args.model == NANO_BANANA_3:
        config_kwargs["http_options"] = types.HttpOptions(timeout=300_000)
    image_config = {}
    if not legacy_flash:
        image_config["image_size"] = (
            "512" if args.resolution == "512px" else args.resolution
        )
    if aspect_ratio:
        image_config["aspect_ratio"] = aspect_ratio
    if args.background:
        image_config["background"] = args.background.upper()
    if args.task:
        image_config["task"] = args.task.upper().replace("-", "_")
    if image_config:
        config_kwargs["image_config"] = types.ImageConfig(**image_config)
    if search_enabled:
        search = types.GoogleSearch()
        if args.search_type:
            search.search_types = types.SearchTypes(
                web_search=types.WebSearch()
                if args.search_type in ("web", "both")
                else None,
                image_search=types.ImageSearch()
                if args.search_type in ("image", "both")
                else None,
            )
        config_kwargs["tools"] = [types.Tool(google_search=search)]

    config = types.GenerateContentConfig(**config_kwargs)
    active_client = client or get_client()
    response = active_client.models.generate_content(
        model=args.model, contents=contents, config=config
    )

    if (
        response.candidates is None
        or len(response.candidates) == 0
        or response.candidates[0].content is None
        or response.candidates[0].content.parts is None
    ):
        raise ValueError("No data received from the API.")

    parts = response.candidates[0].content.parts
    text_parts = []
    thought_parts = []
    for part in parts:
        if part.text is not None:
            if getattr(part, "thought", False):
                thought_parts.append(part.text)
            else:
                text_parts.append(part.text)

    for block_title, block_parts in (
        ("Response Text", text_parts),
        ("Thought Summaries", thought_parts),
    ):
        if not block_parts:
            continue
        print(f"\n{block_title}:")
        for text in block_parts:
            print(text)

    svg = args.task == "svg-layering"
    saved_paths = save_image_parts(parts, args.output, svg=svg)
    save_text_output(args.text_output, text_parts, thought_parts)

    metadata = {
        "model": args.model,
        "model_version": response.model_version,
        "prompt": args.prompt,
        "input_files": args.input_files or [],
        "mask": args.mask,
        "video": args.video,
        "task": args.task,
        "background": args.background,
        "aspect_ratio": aspect_ratio,
        "resolution": args.resolution,
        "google_search_enabled": search_enabled,
        "search_type": args.search_type or ("web" if search_enabled else None),
        "thinking_disabled": args.disable_thinking or not use_thinking,
        "thinking_level": config.thinking_config.thinking_level.lower()
        if use_thinking
        else None,
        "include_thought_summaries": use_thinking
        and config.thinking_config.include_thoughts,
        "response_text": text_parts,
        "thought_summaries": thought_parts,
        "saved_images": saved_paths,
    }
    grounding = response.candidates[0].grounding_metadata
    if grounding and args.metadata_output:
        metadata["grounding_metadata"] = grounding.model_dump(
            mode="json", exclude_none=True
        )
    save_metadata_output(args.metadata_output, metadata)

    if not saved_paths:
        raise RuntimeError(
            "No image data found in the API response. "
            "Try again with a more explicit image-generation prompt."
        )
    if svg and {Path(p).suffix.lower() for p in saved_paths} != {".svg", ".png"}:
        raise RuntimeError(
            f"Incomplete SVG response: expected editable SVG and PNG preview; saved {saved_paths}"
        )
    if args.task == "upscale" and len(saved_paths) != len(args.input_files):
        raise RuntimeError(
            f"Expected one upscaled image per input; saved {saved_paths}"
        )
    if args.history:
        contents.append(response.candidates[0].content)
        # Keep the full model turn, including signed parts, not just the flattened image.
        ensure_parent_dir(args.history)
        history.write_text(
            json.dumps(
                {
                    "model": args.model,
                    "contents": [
                        turn.model_dump(mode="json", exclude_none=True)
                        for turn in contents
                    ],
                }
            ),
            encoding="utf-8",
        )

    for saved_path in saved_paths:
        print(f"\nImage saved to: {saved_path}")

    if args.text_output:
        print(f"Text output saved to: {Path(args.text_output).expanduser().resolve()}")
    if args.metadata_output:
        print(
            f"Metadata output saved to: {Path(args.metadata_output).expanduser().resolve()}"
        )
    return saved_paths


def main(argv=None, client=None):
    try:
        args = parse_args(argv)
        run(args, client=client)
        return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
