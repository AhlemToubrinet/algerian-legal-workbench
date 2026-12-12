"""One device for the local models of Ask, Check and Draft (gateway.config.resolve_device), with a fake torch."""
import sys
import types

import pytest

from gateway import config


def fake_torch(available=True, works=True):
    t = types.ModuleType("torch")
    t.__version__, t.version = "0.0+fake", types.SimpleNamespace(cuda="11.8")
    t.cuda = types.SimpleNamespace(is_available=lambda: available)

    def empty(n, device="cpu"):
        if device.startswith("cuda") and not works:
            raise RuntimeError("CUDA error: CUDA-capable device(s) is/are busy or unavailable")
    t.empty = empty
    return t


@pytest.fixture
def torch_as(monkeypatch):
    def use(**kw):
        monkeypatch.setitem(sys.modules, "torch", fake_torch(**kw))
        monkeypatch.setattr(config, "_resolved", {})
        monkeypatch.delenv("JO_DEVICE", raising=False)
    return use


def test_the_gpu_is_the_default_when_it_works(torch_as):
    torch_as()
    assert config.resolve_device() == "cuda"
    assert config.resolve_device("gpu") == "cuda" and config.resolve_device("gpu:1") == "cuda:1"


def test_auto_falls_back_to_the_cpu_when_the_gpu_cannot_start(torch_as, caplog):
    torch_as(works=False)
    assert config.resolve_device() == "cpu"
    assert "no usable GPU" in caplog.text
    torch_as(available=False)
    assert config.resolve_device("") == "cpu"


def test_an_explicit_gpu_fails_loudly_and_cpu_is_always_cpu(torch_as, monkeypatch):
    torch_as(works=False)
    monkeypatch.setenv("JO_DEVICE", "cuda")
    with pytest.raises(RuntimeError, match="JO_DEVICE=cuda"):
        config.resolve_device()
    assert config.resolve_device("cpu") == "cpu"


def test_jo_device_is_read_when_nothing_is_passed(torch_as, monkeypatch):
    torch_as()
    monkeypatch.setenv("JO_DEVICE", "CPU")
    assert config.resolve_device() == "cpu" and config.device() == "cpu"
