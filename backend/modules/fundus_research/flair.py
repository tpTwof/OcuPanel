"""Offline FLAIR inference for the official safetensors checkpoint."""

from collections.abc import Sequence
from hashlib import file_digest
from io import BytesIO
from pathlib import Path

from PIL import Image

from .service import UnreadablePhoto

MODEL_REVISION = "5f6bdd0a068353dc41a896ba3abdd7c0f6d35938"
PREPROCESS_VERSION = "rgb-long-side-512-bottom-right-pad-v1"
ASSET_HASHES = {
    "model.safetensors": "050334cd934fa3126435c202c41f493ca222fc3fe3ea9c50cf21f67c792a1440",
    "config.json": "4a470c65801cab55fc1cc5854aa2bfebc18428ac1989777e9acefc5a9f0c1444",
    "vocab.txt": "eeaa9875b23b04b4c54ef759d03db9d1ba1554838f8fb26c5d96fa551df93d02",
}
PROMPTS = (
    "A fundus photograph of no or mild diabetic retinopathy",
    "A fundus photograph of moderate or severe nonproliferative or proliferative diabetic retinopathy",
)


class FlairScorer:
    def __init__(self, assets: Path, *, extra_prompts: Sequence[str] = ()) -> None:
        import torch
        from safetensors import safe_open
        from torchvision.models import resnet50
        from torchvision.transforms.functional import resize
        from transformers import BertConfig, BertModel, BertTokenizerFast

        for name, expected in ASSET_HASHES.items():
            with (assets / name).open("rb") as file:
                if file_digest(file, "sha256").hexdigest() != expected:
                    raise ValueError(f"FLAIR 资产校验失败: {name}")

        self.torch = torch
        self.resize = resize
        self.vision = resnet50(weights=None)
        self.vision.fc = torch.nn.Identity()
        self.projection = torch.nn.Linear(2048, 512, bias=False)
        text = BertModel(BertConfig.from_json_file(str(assets / "config.json")))
        text_projection = torch.nn.Linear(768, 512, bias=False)

        with safe_open(assets / "model.safetensors", framework="pt", device="cpu") as weights:
            for module, prefix in (
                (self.vision, "vision_model.model."),
                (self.projection, "vision_model.projection_head_vision.projection."),
                (text, "text_model.model."),
                (text_projection, "text_model.projection_head_text.projection."),
            ):
                state = {
                    key.removeprefix(prefix): weights.get_tensor(key)
                    for key in weights.keys() if key.startswith(prefix)
                }
                if module is text:
                    # Current Transformers regenerates this non-trainable buffer.
                    state.pop("embeddings.position_ids", None)
                module.load_state_dict(state, strict=True)
                module.eval()
            self.scale = weights.get_tensor("logit_scale").clamp(0, 4.6052).exp()

        tokenizer = BertTokenizerFast(vocab_file=str(assets / "vocab.txt"))
        inputs = tokenizer([*PROMPTS, *extra_prompts], truncation=True, padding=True,
                           max_length=77, return_tensors="pt")
        with torch.inference_mode():
            hidden = text(input_ids=inputs.input_ids, attention_mask=inputs.attention_mask,
                          output_hidden_states=True).hidden_states
            selected = torch.stack((hidden[1], hidden[2], hidden[-1])).permute(1, 0, 2, 3)
            self.text_features = self._project(selected.mean(2).mean(1), text_projection)
        self._tokenizer = tokenizer
        self._text = text
        self._text_projection = text_projection

    def encode_prompt_pair(self, prompts: Sequence[str]):
        """Encode a task's prompt pair at its exact pair-padded sequence length for bit-exact parity."""
        inputs = self._tokenizer([*PROMPTS, *prompts], truncation=True, padding=True,
                                 max_length=77, return_tensors="pt")
        with self.torch.inference_mode():
            hidden = self._text(input_ids=inputs.input_ids, attention_mask=inputs.attention_mask,
                                output_hidden_states=True).hidden_states
            selected = self.torch.stack((hidden[1], hidden[2], hidden[-1])).permute(1, 0, 2, 3)
            return self._project(selected.mean(2).mean(1), self._text_projection)[-2:]

    def _project(self, features, projection):
        normalize = self.torch.nn.functional.normalize
        return normalize(projection(normalize(features)), dim=-1)

    def _pixels(self, data: bytes):
        try:
            with Image.open(BytesIO(data)) as image:
                if (image.format not in {"JPEG", "PNG"} or getattr(image, "n_frames", 1) != 1
                        or image.width * image.height > 24_000_000 or len(data) > 10 * 1024 * 1024):
                    raise UnreadablePhoto("无效的单帧彩照")
                scale = max(image.size) / 512
                height, width = int(image.height / scale), int(image.width / scale)
                if min(height, width) < 1:
                    raise UnreadablePhoto("图片尺寸无法判读")
                raw = bytearray(image.convert("RGB").tobytes())
                tensor = self.torch.frombuffer(raw, dtype=self.torch.uint8)
                tensor = tensor.reshape(image.height, image.width, 3).permute(2, 0, 1).float() / 255
        except (Image.DecompressionBombError, OSError, SyntaxError) as error:
            raise UnreadablePhoto("图片无法解码") from error
        tensor = self.resize(tensor, [height, width], antialias=True)
        return self.torch.nn.functional.pad(tensor, (0, 512 - width, 0, 512 - height))

    def image_features(self, images: Sequence[bytes]):
        with self.torch.inference_mode():
            pixels = self.torch.stack([self._pixels(image) for image in images])
            return self._project(self.vision(pixels), self.projection)

    def logits(self, image_features, text_features=None):
        if text_features is None:
            text_features = self.text_features
        with self.torch.inference_mode():
            return (text_features @ image_features.T).T * self.scale

    def score_features(self, image_features, text_features=None) -> list[float]:
        logits = self.logits(image_features, text_features)
        with self.torch.inference_mode():
            return (logits[:, 1] - logits[:, 0]).tolist()

    def __call__(self, images: Sequence[bytes]) -> list[float]:
        return self.score_features(self.image_features(images))
