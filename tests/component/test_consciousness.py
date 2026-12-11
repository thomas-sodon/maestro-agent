"""Component tests for consciousness."""

from __future__ import annotations

import pytest

from maestro.consciousness import Consciousness
from tests.component.conftest import write_self_model

# ---- Growth tests ----


@pytest.mark.asyncio
async def test_self_model_persists_across_instances(memory_dir):
    write_self_model(memory_dir, values=["honesty"])
    c1 = Consciousness(memory_dir)
    model = c1.load_self_model()
    model.values.append("curiosity")
    c1.save_self_model(model)
    c2 = Consciousness(memory_dir)
    model2 = c2.load_self_model()
    assert "curiosity" in model2.values
    assert "honesty" in model2.values
