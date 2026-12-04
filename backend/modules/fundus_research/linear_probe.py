"""Frozen positive-only FLAIR classifier for the local research workflow."""

import json
from hashlib import sha256
from pathlib import Path

PROBE_VERSION = "flair-dr-linear-probe-v1"
PROBE_THRESHOLD = 0.2282363966360309
WEIGHTS_SHA256 = "d078419b6def977ccf9f2eb0bc64d17712a0fa9c86d0f2f804f6f3a32bd484fa"


def build_feature_scorer(flair):
    path = Path(__file__).with_name("flair_linear_probe_weights.json")
    weights = path.read_text(encoding="utf-8")
    if sha256(weights.encode("utf-8")).hexdigest() != WEIGHTS_SHA256:
        raise ValueError("FLAIR 研究分类器参数校验失败")
    profile = json.loads(weights)
    beta = flair.torch.tensor(profile["beta"], dtype=flair.torch.float64)
    intercept = profile["intercept"]

    def score(features):
        return (features.double() @ beta + intercept).tolist()

    return score


def build_scorer(flair):
    score_features = build_feature_scorer(flair)

    def score(images):
        return score_features(flair.image_features(images))

    return score
