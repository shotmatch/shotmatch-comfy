import json

import pytest
import torch

import shotmatch_nodes.nodes as nodes
from conftest import KEY, STATE, Interrupted
from shotmatch_nodes import catalog, client, images, key
from shotmatch_nodes.errors import ShotMatchError

Look, Match = nodes.ShotMatchFilmLook, nodes.ShotMatchColorMatch
LOOK = dict(
    color_preset="none", other_preset_id="", preset_intensity=0.8, grain="emulsion", film="tungsten_500",
    film_format="super_35", grain_intensity=0.15, push=0, grain_seed=7, glow="halation", glow_intensity=0.3,
    lens="none", lens_intensity=1.0, credit_limit=8,
)
OFF = dict(grain="none", glow="none", lens="none")


def picture(count=1, height=6, width=9, channels=3):
    # Whole 8-bit steps, so the round trip is exact.
    values = torch.arange(count * height * width * channels) * 37 % 256
    return values.reshape(count, height, width, channels).float() / 255


def look(run, image, **changes):
    return run(Look, image=image, **{**LOOK, **changes})


# --- success -------------------------------------------------------------------------------

def test_effects_only_costs_one_credit(run, mock):
    image = picture()
    result = look(run, image)
    assert torch.allclose(result, 1 - image, atol=1e-6)
    assert result.dtype == torch.float32
    path, body = mock.submits[0]
    assert path == "/film-effects/apply" and mock.balance == 99
    assert body["effects"]["noise"] == {
        "enabled": True, "engine": "emulsion", "film": "tungsten_500", "gate": "super_35",
        "intensity": 0.15, "push": 0, "seed": 7,
    }
    assert body["effects"]["bloom"]["color_tint"] == "#ff3c0a"


def test_preset_only_costs_one_credit(run, mock):
    look(run, picture(), color_preset="golden_hour", **OFF)
    assert mock.submits[0][0] == "/presets/golden_hour/apply" and mock.balance == 99


def test_preset_and_effects_cost_two_credits(run, mock):
    look(run, picture(), color_preset="golden_hour", lens="anamorphic", glow="bloom")
    path, body = mock.submits[0]
    assert path == "/stacks/apply" and mock.balance == 98 and len(mock.submits) == 1
    assert [s["type"] for s in body["steps"]] == ["effect", "preset", "effect"]
    assert list(body["steps"][0]["params"]["effects"]) == ["lens"]
    assert body["steps"][1]["params"] == {"preset_name": "golden_hour"}
    assert "color_tint" not in body["steps"][2]["params"]["effects"]["bloom"]


def test_everything_off_is_free_and_needs_no_key(run, mock, monkeypatch):
    monkeypatch.delenv("SHOTMATCH_API_KEY")
    image = picture()
    assert look(run, image, **OFF) is image
    assert run(Match, image=image, reference=image, method="natural", intensity=0.0, credit_limit=1) is image
    assert mock.events == []


def test_other_preset_id(run, mock):
    look(run, picture(), other_preset_id=" my_preset_1 ", **OFF)
    assert mock.submits[0][0] == "/presets/my_preset_1/apply"
    with pytest.raises(ShotMatchError, match="not a preset id"):
        look(run, picture(), other_preset_id="../account", **OFF)


@pytest.mark.parametrize("method", catalog.METHODS)
def test_match(run, mock, method):
    image = picture(2)
    result = run(Match, image=image, reference=picture(1, 4, 5), method=method, intensity=0.8, credit_limit=8)
    assert torch.allclose(result, 1 - image, atol=1e-6)
    assert mock.balance == 98
    assert len(mock.uploads) == 3  # the reference is uploaded once
    assert mock.submits[0][1]["reference_key"] == mock.submits[1][1]["reference_key"]


def test_one_reference_per_image(run, mock):
    run(Match, image=picture(2), reference=picture(2, 4, 5), method="natural", intensity=1.0, credit_limit=8)
    assert mock.submits[0][1]["reference_key"] != mock.submits[1][1]["reference_key"]
    with pytest.raises(ShotMatchError, match="reference has 2 images and the batch has 3"):
        run(Match, image=picture(3), reference=picture(2), method="natural", intensity=1.0, credit_limit=8)


def test_batch_order_seed_and_progress(run, mock):
    image = picture(3)
    result = look(run, image, grain_seed=0xFFFFFFFF)
    assert torch.allclose(result, 1 - image, atol=1e-6)
    assert [b["effects"]["noise"]["seed"] for _, b in mock.submits] == [0xFFFFFFFF, 0, 1]
    assert STATE.progress == [(1, 3), (2, 3), (3, 3)]


def test_alpha_is_kept_and_not_sent(run, mock):
    image = picture(2, channels=4)
    result = look(run, image)
    assert result.shape == image.shape
    assert torch.equal(result[..., 3], image[..., 3])
    assert torch.allclose(result[..., :3], 1 - image[..., :3], atol=1e-6)


def test_out_of_range_values_are_clipped():
    image = torch.tensor([[[float("nan"), -2.0, 5.0], [0.0, 1.0, 0.5]]])
    data, kind = images.encode(image)
    assert kind == "image/png"
    assert (images.decode(data, 1, 2) * 255).round().int().tolist() == [[[0, 0, 255], [0, 255, 128]]]


def test_over_25_mb_uses_jpeg_then_stops(monkeypatch):
    # A soft gradient with light fixed noise: like a photo, always smaller as a JPEG than as a PNG.
    noise = torch.rand(256, 256, 3, generator=torch.Generator().manual_seed(1)) * 0.05
    image = torch.linspace(0.1, 0.9, 256).view(1, 256, 1) + noise
    size = len(images.encode(image)[0])
    monkeypatch.setattr(images, "MAX_UPLOAD", size - 1)
    assert images.encode(image)[1] == "image/jpeg"
    monkeypatch.setattr(images, "MAX_UPLOAD", 100)
    with pytest.raises(ShotMatchError, match="25 MB"):
        images.encode(image)


def test_result_given_at_once(run, mock):
    mock.direct_result = True
    look(run, picture())
    assert mock.polls == 0


# --- slow, failing, cancelled --------------------------------------------------------------

def test_slow_task_with_temporary_problems(run, mock):
    mock.poll_answers = ["pending", (429, {}, {"Retry-After": "0"}), "processing", (503, {}, {"Retry-After": "0"})]
    mock.download_statuses = [503]
    look(run, picture())
    assert mock.polls == 5 and mock.downloads == 2 and len(mock.submits) == 1


def test_failed_task(run, mock):
    mock.poll_answers = ["failed"]
    with pytest.raises(ShotMatchError, match="Processing failed.*img_1"):
        look(run, picture())
    assert len(mock.submits) == 1
    look(run, picture())  # a new run is a new job
    assert len(mock.submits) == 2


def test_timeout_then_collect_without_paying_again(run, mock, monkeypatch):
    mock.poll_answers = ["processing"] * 1000
    with monkeypatch.context() as patch:
        patch.setattr(client, "JOB_TIMEOUT", 0.2)
        with pytest.raises(ShotMatchError, match="collect it at no extra cost"):
            look(run, picture())
    mock.poll_answers = []
    look(run, picture())
    assert len(mock.submits) == 1


def test_cancel_then_collect_without_paying_again(run, mock):
    mock.poll_answers = ["processing"] * 1000
    mock.on_submit = lambda: setattr(STATE, "cancel", True)  # pressed while the paid call is on its way
    with pytest.raises(Interrupted):
        look(run, picture())
    assert len(mock.submits) == 1 and mock.polls == 0
    mock.poll_answers, mock.on_submit = [], lambda: None
    look(run, picture())
    assert len(mock.submits) == 1


def test_cancel_before_the_paid_call(run, mock):
    STATE.cancel = True
    with pytest.raises(Interrupted):
        look(run, picture())
    assert mock.submits == []


def test_batch_that_stops_halfway_pays_only_the_rest(run, mock):
    def limit_second():
        if len(mock.submits) == 2:
            mock.submit_answers = [(429, {"error": "Too many requests"}, {"Retry-After": "12"})]

    mock.on_submit = limit_second
    with pytest.raises(ShotMatchError, match="Wait 12 seconds"):
        look(run, picture(3))
    assert mock.balance == 99
    mock.on_submit = lambda: None
    look(run, picture(3))
    assert mock.balance == 97  # three images, three credits in all


# --- refusals ------------------------------------------------------------------------------

@pytest.mark.parametrize("status, body, message", [
    (400, {"error": "Validation error", "details": [{"msg": "bad value"}]}, "400.*Validation error.*bad value"),
    (401, {"error": "API key required"}, "401.*account/api-keys"),
    (402, {"error": "Insufficient credits", "credits_required": 1, "credits_remaining": 0}, "needs 1, you have 0"),
    (403, {"error": "This feature requires a paid plan"}, "403.*paid plan"),
    (429, {"error": "Too many requests"}, "429.*Wait a minute"),
    (500, {"error": "Processing failed"}, "500.*may have been accepted"),
    (202, {"success": True}, "without a job number"),
])
def test_paid_call_is_never_repeated(run, mock, status, body, message):
    mock.submit_answers = [(status, body, {})]
    with pytest.raises(ShotMatchError, match=message) as caught:
        look(run, picture())
    assert len(mock.submits) == 1
    assert KEY not in str(caught.value)


def test_lost_connection_during_the_paid_call(run, mock):
    mock.drop_submit = True
    with pytest.raises(ShotMatchError, match="not sent again"):
        look(run, picture())
    assert len(mock.submits) == 1


def test_wrong_key(run, mock, monkeypatch):
    monkeypatch.setenv("SHOTMATCH_API_KEY", "wrong")
    with pytest.raises(ShotMatchError, match="401"):
        look(run, picture())
    assert mock.submits == []


def test_refused_upload(run, mock):
    mock.put_status = 403
    with pytest.raises(ShotMatchError, match="upload was refused"):
        look(run, picture())
    assert mock.submits == []


def test_wrong_size_and_broken_file(run, mock):
    mock.result = lambda sent: sent.resize((3, 3))
    with pytest.raises(ShotMatchError, match="3x3 image for a 9x6"):
        look(run, picture())
    mock.result = lambda sent: b"not an image"
    with pytest.raises(ShotMatchError, match="not a readable image"):
        look(run, picture(), grain_seed=8)


def test_credit_limit_stops_before_anything_is_sent(run, mock):
    with pytest.raises(ShotMatchError, match="would use 10 ShotMatch credits for 5 image"):
        look(run, picture(5), color_preset="nordic")
    assert mock.events == []


# --- key -----------------------------------------------------------------------------------

def test_no_key(run, mock, monkeypatch):
    monkeypatch.delenv("SHOTMATCH_API_KEY")
    with pytest.raises(ShotMatchError, match="account/api-keys"):
        look(run, picture())
    assert mock.events == []


def test_key_file(mock, monkeypatch):
    monkeypatch.delenv("SHOTMATCH_API_KEY")
    key.key_file().parent.mkdir()
    key.key_file().write_bytes(b"\xef\xbb\xbfabc_123\r\n")
    assert key.load_api_key() == "abc_123"
    key.key_file().write_text("two words")
    with pytest.raises(ShotMatchError, match="not valid") as caught:
        key.load_api_key()
    assert "two words" not in str(caught.value)


def test_no_node_has_a_key_or_seed_input():
    for node in (Look, Match):
        ids = [item.id for item in node.define_schema().inputs]
        assert not [i for i in ids if "key" in i or i in ("seed", "noise_seed")]


# --- preset list ---------------------------------------------------------------------------

def test_preset_list_is_refreshed_only_when_a_node_runs(run, mock):
    assert "new_mood" not in catalog.color_presets() and mock.events == []
    look(run, picture())
    look(run, picture(), grain_seed=9)
    assert mock.events.count("presets") == 1
    names = catalog.color_presets()
    assert "new_mood" in names and "moonlight" in names
    assert not {"some_film_title", "era_instagram", "../bad"} & set(names)
    assert json.loads(catalog._cache_file().read_text())["presets"] == ["golden_hour", "new_mood", "teal_orange"]


def test_damaged_preset_cache_is_ignored(mock):
    catalog._cache_file().parent.mkdir()
    catalog._cache_file().write_text("[1, 2")
    assert catalog.color_presets() == catalog.FALLBACK_PRESETS


def test_menus_match_the_published_api():
    from conftest import SPEC

    def values(schema, field):
        found = SPEC["schemas"][schema]["properties"][field]
        return found.get("enum") or next(o["enum"] for o in found["anyOf"] if "enum" in o)

    assert catalog.LENSES == values("LensParams", "preset")
    assert catalog.FILMS == values("NoiseParams", "film")
    assert catalog.FORMATS == values("NoiseParams", "gate")
    assert catalog.METHODS == values("MatchRequest", "method")


def test_calls_are_spaced(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(client.time, "monotonic", lambda: clock[0])
    pace = client._Pace()
    waits = [pace.reserve(submit=True) for _ in range(3)] + [pace.reserve(submit=False)]
    assert waits == pytest.approx([0, 2.1, 4.2, 5.3])


def test_job_memory_is_bounded():
    memory = client.JobMemory(max_jobs=3, max_bytes=10)
    for name in "abcd":
        memory.put(name, client.Job(task_id=name, result=b"12345"))
    assert memory.get("a") is None
    assert [memory.get(n).result for n in "bcd"] == [None, b"12345", b"12345"]
