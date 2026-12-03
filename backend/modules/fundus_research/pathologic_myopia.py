"""Exploratory score for myopia-associated posterior fundus changes."""

TASK = "pathologic_myopia_fundus"
VERSION = "flair-pathologic-myopia-logit-margin-v1"
REQUIRED_VIEWS = ("macula", "optic_disc")
PROMPTS = (
    "A color fundus photograph without myopic retinal or choroidal atrophy at the posterior pole.",
    "A color fundus photograph showing patchy chorioretinal atrophy at the posterior pole associated with pathologic myopia.",
)
