"""Exploratory FLAIR score for retinitis pigmentosa-related visible features."""

TASK = "retinitis_pigmentosa_fundus"
VERSION = "flair-retinitis-pigmentosa-logit-margin-v1"
REQUIRED_VIEWS = ("peripheral_retina",)
PROMPTS = (
    "A widefield color fundus photograph with normal midperipheral retinal pigmentation and retinal vessels.",
    "A widefield color fundus photograph with midperipheral bone-spicule pigmentation and attenuated retinal vessels associated with retinitis pigmentosa.",
)
