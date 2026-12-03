"""FLAIR score for optic-disc appearance associated with glaucoma."""

TASK = "glaucoma_optic_disc"
VERSION = "flair-glaucoma-logit-margin-v1"
REQUIRED_VIEWS = ("optic_disc",)
PROMPTS = (
    "A color fundus photograph of a normal optic disc.",
    "A color fundus photograph of glaucomatous optic disc cupping with thinning of the neuroretinal rim.",
)
