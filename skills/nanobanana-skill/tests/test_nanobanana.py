from contextlib import redirect_stderr, redirect_stdout
import base64
import io
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import httpx
from google import genai
from google.genai import types
from PIL import Image


SKILL_DIR = Path(__file__).resolve().parents[1]
MODULE_PATH = SKILL_DIR / "nanobanana.py"
SPEC = importlib.util.spec_from_file_location("nanobanana", MODULE_PATH)
nanobanana = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(nanobanana)


def image_bytes(mode="RGB", color="red", size=(2, 2)):
    buffer = io.BytesIO()
    Image.new(mode, size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def response_with_parts(*parts):
    return types.GenerateContentResponse(
        model_version="fixture-model-version",
        candidates=[
            types.Candidate(content=types.Content(role="model", parts=list(parts)))
        ],
    )


class FakeModels:
    def __init__(self, response):
        self.response = response
        self.params = None

    def generate_content(self, **params):
        self.params = params
        return self.response


class FakeClient:
    def __init__(self, response):
        self.models = FakeModels(response)


class ArgumentTests(unittest.TestCase):
    def test_help_does_not_require_api_key(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit) as raised:
                    nanobanana.parse_args(["--help"])

        self.assertEqual(raised.exception.code, 0)

    def test_missing_api_key_is_reported_when_client_is_needed(self):
        with mock.patch.object(nanobanana, "load_dotenv"):
            with mock.patch.dict(os.environ, {}, clear=True):
                with self.assertRaisesRegex(RuntimeError, "GEMINI_API_KEY"):
                    nanobanana.get_client()


class ExecutionTests(unittest.TestCase):
    def test_missing_input_fails_before_api_call(self):
        args = nanobanana.parse_args(
            ["--prompt", "edit", "--input", "/definitely/missing.png"]
        )
        client = FakeClient(response_with_parts())

        with self.assertRaises(FileNotFoundError):
            nanobanana.run(args, client=client)

        self.assertIsNone(client.models.params)

    def test_generation_saves_image_and_creates_parent(self):
        image_part = types.Part.from_bytes(data=image_bytes(), mime_type="image/png")
        client = FakeClient(response_with_parts(image_part))

        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "nested" / "image.png"
            args = nanobanana.parse_args(
                ["--prompt", "draw a cat", "--output", str(output_path)]
            )

            with redirect_stdout(io.StringIO()):
                saved_paths = nanobanana.run(args, client=client)

            self.assertEqual(saved_paths, [str(output_path.resolve())])
            self.assertTrue(output_path.is_file())
            self.assertEqual(client.models.params["model"], "gemini-nano-banana-3")

    def test_text_only_response_is_a_failure_after_optional_outputs_are_saved(self):
        text_part = types.Part.from_text(text="No image generated")
        client = FakeClient(response_with_parts(text_part))

        with tempfile.TemporaryDirectory() as temp_dir:
            metadata_path = Path(temp_dir) / "metadata.json"
            args = nanobanana.parse_args(
                [
                    "--prompt",
                    "draw a cat",
                    "--metadata-output",
                    str(metadata_path),
                ]
            )

            with redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(RuntimeError, "No image data"):
                    nanobanana.run(args, client=client)

            self.assertTrue(metadata_path.is_file())

    def test_main_returns_nonzero_for_runtime_errors(self):
        with mock.patch.object(
            nanobanana,
            "get_client",
            side_effect=RuntimeError("missing key"),
        ):
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                exit_code = nanobanana.main(["--prompt", "draw a cat"])

        self.assertEqual(exit_code, 1)


class WireTests(unittest.TestCase):
    """Exercise the installed SDK's Developer API serializer without network access."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.output = self.root / "result.png"
        self.png = image_bytes("RGBA", (255, 0, 0, 0))
        self.parts = [self.inline("image/png", self.png)]
        self.requests = []

        def respond(request):
            self.requests.append((request.url.path, json.loads(request.content)))
            return httpx.Response(
                200,
                json={
                    "modelVersion": "fixture-version",
                    "candidates": [
                        {
                            "content": {"role": "model", "parts": self.parts},
                            "groundingMetadata": {"webSearchQueries": ["fixture"]},
                        }
                    ],
                },
            )

        transport = httpx.Client(transport=httpx.MockTransport(respond))
        self.addCleanup(transport.close)
        self.client = genai.Client(
            api_key="sk-dummy",
            http_options={
                "api_version": "v1beta",
                "httpx_client": transport,
            },
        )
        self.addCleanup(self.client.close)

    @staticmethod
    def inline(mime, data, **fields):
        return dict(
            inlineData={"mimeType": mime, "data": base64.b64encode(data).decode()},
            **fields,
        )

    def invoke(self, *args):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            parsed = nanobanana.parse_args(
                ["--output", str(self.output), *map(str, args)]
            )
            return nanobanana.run(parsed, client=self.client)

    def test_transparent_layers_search_and_metadata(self):
        self.parts = [
            self.inline("image/png", self.png, thought=True),
            self.inline("image/png", image_bytes()),
            self.inline("image/png", self.png),
        ]
        metadata = self.root / "run.json"
        paths = self.invoke(
            "--prompt",
            "separate layers",
            "--background",
            "auto",
            "--search-type",
            "both",
            "--metadata-output",
            metadata,
        )
        self.assertEqual(paths, [str(self.output), str(self.root / "result-2.png")])
        with Image.open(paths[1]) as layer:
            self.assertEqual(layer.getpixel((0, 0))[3], 0)
        url, body = self.requests[-1]
        self.assertEqual(url, "/v1beta/models/gemini-nano-banana-3:generateContent")
        self.assertEqual(
            body["generationConfig"]["imageConfig"],
            {"imageSize": "1K", "background": "AUTO"},
        )
        self.assertEqual(
            body["tools"][0]["googleSearch"]["searchTypes"],
            {"web_search": {}, "image_search": {}},
        )
        meta = json.loads(metadata.read_text())
        self.assertEqual(meta["model_version"], "fixture-version")
        self.assertEqual(meta["grounding_metadata"]["web_search_queries"], ["fixture"])

    def test_history_replays_signed_content_and_video_reference(self):
        self.parts[0]["thoughtSignature"] = base64.b64encode(b"\xff\x80sig").decode()
        history = self.root / "history.json"
        uri = "https://youtu.be/example"
        self.invoke(
            "--prompt",
            "draw the scene",
            "--video",
            uri,
            "--history",
            history,
            "--resolution",
            "1152x896",
            "--background",
            "transparent",
        )
        self.invoke("--prompt", "change only the color", "--history", history)
        body = self.requests[-1][1]
        self.assertEqual(
            [c["role"] for c in body["contents"]], ["user", "model", "user"]
        )
        self.assertEqual(body["contents"][0]["parts"][0]["fileData"]["file_uri"], uri)
        replay = body["contents"][1]["parts"][0]
        self.assertEqual(
            base64.urlsafe_b64decode(replay["thoughtSignature"]), b"\xff\x80sig"
        )
        self.assertEqual(
            base64.urlsafe_b64decode(replay["inlineData"]["data"]), self.png
        )
        self.assertEqual(
            self.requests[0][1]["generationConfig"]["imageConfig"],
            {"imageSize": "1152x896", "background": "TRANSPARENT"},
        )

    def test_upscale_image_only_and_no_tools_or_thinking(self):
        source = self.root / "source.png"
        source.write_bytes(image_bytes(size=(32, 24)))
        self.invoke("--input", source, "--task", "upscale")
        body = self.requests[-1][1]
        self.assertEqual(
            body["generationConfig"],
            {
                "imageConfig": {"task": "UPSCALE", "imageSize": "2K"},
                "responseModalities": ["IMAGE"],
            },
        )
        self.assertEqual(set(body["contents"][0]["parts"][0]), {"inlineData"})
        self.assertNotIn("tools", body)
        with self.assertRaisesRegex(ValueError, "2K first"):
            self.invoke("--input", source, "--task", "upscale", "--resolution", "8K")
        self.assertEqual(len(self.requests), 1)

    def test_mask_tags_and_validation_before_request(self):
        source = self.root / "source.png"
        mask = self.root / "mask.png"
        source.write_bytes(image_bytes(size=(512, 512)))
        mask.write_bytes(image_bytes("L", 255, (512, 512)))
        self.invoke("--prompt", "change the color", "--input", source, "--mask", mask)
        parts = self.requests[-1][1]["contents"][0]["parts"]
        self.assertEqual(
            [
                p["imageMetadata"]["reference_type"]
                for p in parts
                if "imageMetadata" in p
            ],
            ["BASE_IMAGE", "MASK"],
        )
        for invalid in (
            image_bytes(),
            image_bytes("L", 128, (512, 512)),
            image_bytes("L", 0, (512, 512)),
        ):
            mask.write_bytes(invalid)
            with self.assertRaisesRegex(ValueError, "Mask must"):
                self.invoke("--prompt", "change", "--input", source, "--mask", mask)
        self.assertEqual(len(self.requests), 1)

    def test_svg_preserves_vector_and_separate_preview(self):
        svg = b'<svg xmlns="http://www.w3.org/2000/svg"><g><text>Title</text></g></svg>'
        self.parts.append(self.inline("image/svg+xml", svg))
        target = self.root / "cover.svg"
        self.invoke("--prompt", "cover", "--task", "svg-layering", "--output", target)
        body = self.requests[-1][1]
        self.assertNotIn("tools", body)
        self.assertEqual(
            body["generationConfig"]["imageConfig"]["task"], "SVG_LAYERING"
        )
        self.assertEqual(target.read_bytes(), svg)
        self.assertEqual(target.with_suffix(".png").read_bytes(), self.png)
        self.parts.pop()
        with self.assertRaisesRegex(RuntimeError, "Incomplete SVG"):
            self.invoke(
                "--prompt", "cover", "--task", "svg-layering", "--output", target
            )

    def test_old_models_keep_their_ids_and_receive_no_v3_fields(self):
        for model in (
            "gemini-nano-banana-2.1",
            "gemini-3.1-flash-image",
            "gemini-3-pro-image",
            "gemini-2.5-flash-image",
        ):
            with self.subTest(model=model):
                self.invoke("--prompt", "cover", "--model", model, "--size", "832x1248")
                url, body = self.requests[-1]
                self.assertIn(f"/{model}:", url)
                config = body["generationConfig"]
                expected = {"aspectRatio": "2:3"}
                if model == "gemini-2.5-flash-image":
                    self.assertNotIn("thinkingConfig", config)
                    self.assertNotIn("tools", body)
                else:
                    expected["imageSize"] = "1K"
                self.assertEqual(config["imageConfig"], expected)
        self.invoke(
            "--prompt",
            "small",
            "--model",
            "gemini-3.1-flash-image",
            "--resolution",
            "512px",
        )
        self.assertEqual(
            self.requests[-1][1]["generationConfig"]["imageConfig"]["imageSize"], "512"
        )

    def test_reject_invalid_option_combinations_locally(self):
        for opts in (
            ["--model", "gemini-nano-banana-2.1", "--background", "transparent"],
            ["--resolution", "512px"],
            ["--resolution", "1200x800", "--size", "832x1248"],
            ["--task", "upscale", "--input", "photo.png"],
            ["--background", "transparent", "--output", "photo.jpg"],
            ["--task", "svg-layering", "--search-type", "web"],
        ):
            with self.subTest(opts=opts), self.assertRaises(SystemExit):
                self.invoke("--prompt", "test", *opts)
        self.assertFalse(self.requests)


if __name__ == "__main__":
    unittest.main()
