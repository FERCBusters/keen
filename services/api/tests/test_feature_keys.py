"""Feature availability is read only by the keys Keen defines.

A misspelt key is refused rather than read as on or off, every key the
entity and section maps hand to the feature state is a defined one, and each
feature has exactly one deployment setting (KEEN_FEATURE_<KEY>).
"""

import pytest
from app.security.feature_policy import FEATURES
from app.services import features as catalogue
from mosp.services import features


@pytest.mark.parametrize("configured", [{}, {"isms": False}])
def test_an_unknown_feature_key_is_refused_whatever_the_settings(configured):
    state = features.compile_state(FEATURES, 1, configured)
    for read in (state.enabled, state.require):
        with pytest.raises(ValueError, match="^Unknown feature$"):
            read("telepathy")
    # A refused key in a list refuses the whole requirement.
    with pytest.raises(ValueError, match="^Unknown feature$"):
        state.require("controls", "telepathy")


def test_every_mapped_feature_key_is_defined():
    mapped = set(catalogue.ENTITY_FEATURES.values()) | set(
        catalogue.SECTION_FEATURES.values()
    )
    assert mapped <= catalogue.KEYS
    state = features.compile_state(FEATURES, 1, {})
    assert all(state.enabled(key) for key in sorted(mapped))


def test_each_feature_has_one_deployment_setting():
    from app.core.config import Settings

    settings = {
        name.removeprefix("feature_")
        for name in Settings.model_fields
        if name.startswith("feature_")
    }
    assert settings == catalogue.KEYS
    assert FEATURES.deployment_settings
