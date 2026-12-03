"""Exploratory color-fundus score for macular appearance associated with AMD."""

TASK = "amd_macular_findings"
VERSION = "flair-amd-logit-margin-v1"
REQUIRED_VIEWS = ("macula",)
PROMPTS = (
    "A color fundus photograph of the macula without drusen or macular pigment changes.",
    "A color fundus photograph of macular drusen and retinal pigment changes associated with age-related macular degeneration.",
)
