---
name: nanobanana-skill
description: Generate, edit, or composite images with Gemini/Nanobanana. Default for image requests without a named provider; do not override a different provider the user chose.
---

# Nanobanana Image Skill

Use the bundled `nanobanana.py` to generate, edit, or upscale images with Gemini. Default to **Nano Banana 3** (`gemini-nano-banana-3`). Honor an explicit `--model`, including the previous default `gemini-nano-banana-2.1`, `gemini-3.1-flash-image`, `gemini-3-pro-image`, and `gemini-2.5-flash-image`. Do not silently fall back.

## Requirements

1. `GEMINI_API_KEY` in `~/.nanobanana.env` (`GEMINI_API_KEY=sk-dummy`) or the shell environment.
2. Install or update the dependencies from `requirements.txt` (the new image fields require `google-genai>=3.8.0`).
3. The executable is `nanobanana.py` in this same skill directory. Resolve its absolute path once before running it.

The CLI can print `--help` without credentials. It validates local input files before creating an API client and exits non-zero when the API returns no image.

## Defaults

For normal Nano Banana 3 requests, use `1K`, high thinking with summaries, and web grounding. Use `--thinking-level minimal` for speed, `medium` for a balance, and `--disable-google-search` for purely imaginative work. For visual accuracy of real landmarks or products, choose `--search-type image` or `both`. Use `--metadata-output` for the returned search queries and attributions when available.

Leaving aspect ratio unspecified is usually better for edits, because Gemini can match the input image shape. For text-only generation, set one only when the user implies a format such as poster, square post, banner, phone wallpaper, or ultrawide hero.

Use `2K` for native fine detail; `4K` and `8K` use upscaling. On Nano Banana 3, `--resolution WIDTHxHEIGHT` requests custom pixel dimensions; omit `--aspect-ratio` and `--size` in that case. The old `--size` presets still mean aspect ratio, not exact pixels. For a `512px` draft, select `gemini-3.1-flash-image`. Run `python3 /absolute/path/to/nanobanana.py --help` for options.

For **transparent assets, masks, separate layers, editable SVG, direct upscaling, video references, or a multi-turn edit**, use the matching recipe in [Nano Banana 3 controls](references/nano-banana-3.md). For a brand brief, give the actual hex values, typeface name, and exact copy in the prompt; they are visual guidance, not font or color API parameters.

## Run it

Generate from text:

```bash
python3 /absolute/path/to/nanobanana.py \
  --prompt "Create a high-end coffee bag package design with tactile paper texture and clear typography" \
  --output /absolute/path/to/output/package.png
```

Edit or composite — pass the relevant references together with `--input` (up to 14 images):

```bash
python3 /absolute/path/to/nanobanana.py \
  --prompt "Turn these product photos into a clean ecommerce hero image with a soft studio shadow and subtle headline area" \
  --input /absolute/path/to/ref1.png /absolute/path/to/ref2.png \
  --aspect-ratio 4:5 \
  --output /absolute/path/to/output/hero.png
```

Grounded generation, saving the model's text and metadata alongside the image:

```bash
python3 /absolute/path/to/nanobanana.py \
  --prompt "Use Google Search to ground an editorial illustration about the most recent lunar mission and create a clean magazine cover concept" \
  --text-output /absolute/path/to/output/cover.txt \
  --metadata-output /absolute/path/to/output/cover.json \
  --output /absolute/path/to/output/cover.png
```

Then report the saved path(s), whether search grounding stayed enabled, where any text or thought summaries landed, and any warning from the run. If the model returns text but no image, say so plainly and suggest a more explicitly image-focused prompt rather than presenting the run as a success.

## Prompting

Good Nanobanana prompts are production briefs, not art wishes: subject, visual style, composition or camera framing, any required text, the output's use case, and constraints such as brand colors, negative space, or realism level.

```text
Create a premium sparkling water can advertisement. Use a cold studio product-photo look, silver highlights, condensation droplets, and a clean dark-teal background. Leave negative space in the upper-right for headline copy.
```

For edits, say what to preserve as well as what to change:

```text
Keep the shoe silhouette and logo placement intact. Replace the background with a bright outdoor basketball court, add dynamic afternoon shadows, and keep the image looking like a real sports campaign photo.
```

## When a run fails

Check credential presence without printing its value, input readability, and output writability. For an unsupported option, consult the helper's accepted values. Correct assistant-chosen options within the requested result, but do not silently switch a user-selected model or provider. Before a bounded retry, check whether the earlier attempt already produced output; report the actual error if recovery would require new authority or changing the request.
