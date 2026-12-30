import json

import pytest
import torch

from conftest import KEY, STATE, Interrupted
from shotmatch_nodes import catalog, client, images, key, render_nodes, settings_nodes, stack
from shotmatch_nodes.errors import ShotMatchError
from shotmatch_nodes.render_nodes import ShotMatchColorMatch as Match, ShotMatchRender as Render

SETTINGS = {node.define_schema().node_id.removeprefix("ShotMatch"): node for node in settings_nodes.NODES}
EFFECTS_1_CREDIT = {"Grain", "Halation", "Bloom", "Lens", "Vignette", "ChromaticAberration", "ScratchesDust"}


def defaults(node):
    return {i.id: i.options["default"] for i in node.define_schema().inputs if "default" in i.options}


def chain(*names, **changes):
    """A stack made of the named settings nodes with their default values."""
    value = None
    for name in names:
        node = SETTINGS[name]
        value = node.execute(**{**defaults(node), **changes}, stack=value).result[0]
    return value


def picture(count=1, height=6, width=9, channels=3):
    # Whole 8-bit steps, so the round trip is exact.
    values = torch.arange(count * height * width * channels) * 37 % 256
    return values.reshape(count, height, width, channels).float() / 255


def look(run, image, grain_seed=7, **changes):
    """Grain and halation: one credit."""
    settings = settings_nodes.ShotMatchHalation.execute(
        **defaults(SETTINGS["Halation"]), stack=chain("Grain", grain_seed=grain_seed)).result[0]
    return run(Render, **{"image": image, "stack": settings, "mode": "render", "credit_limit": 8, **changes})


# --- settings and merge --------------------------------------------------------------------

@pytest.mark.parametrize("name", [n for n in SETTINGS if n != "Flicker"])
def test_each_settings_node_with_defaults(run, mock, name):
    image = picture()
    result = run(Render, image=image, stack=chain(name), mode="render", credit_limit=8)
    assert torch.allclose(result, 1 - image, atol=1e-6)
    expected = 1 if name in EFFECTS_1_CREDIT or name == "Look" else 2
    assert mock.balance == 100 - expected and len(mock.submits) == 1
    assert f"{expected} credit" in STATE.shown[0]


@pytest.mark.parametrize("names", [list(SETTINGS), list(reversed(SETTINGS))])
def test_full_chain_is_one_call_in_engine_order(run, mock, names):
    run(Render, image=picture(), stack=chain(*names), mode="render", credit_limit=2)
    (path, body), = mock.submits
    assert path == "/stacks/apply" and mock.balance == 98
    assert [s["type"] for s in body["steps"]] == [
        "effect", "adjust", "preset", "paper", "effect", "effect", "ntsc",
    ]
    assert [list(s["params"]["effects"]) for s in body["steps"] if s["type"] == "effect"] == [
        ["lens"], ["bloom"], ["bloom", "chromatic_aberration", "vignette", "scratch_dust", "noise"],
    ]
    bloom, film = body["steps"][4]["params"]["effects"]["bloom"], body["steps"][5]["params"]["effects"]
    assert "color_tint" not in bloom and film["bloom"]["color_tint"] == "#ff3c0a"
    assert film["noise"]["engine"] == "emulsion" and film["noise"]["intensity"] == 0.24
    assert film["chromatic_aberration"]["red_shift"] == -film["chromatic_aberration"]["blue_shift"]


def test_print_paper(run, mock):
    value = SETTINGS["PrintPaper"].execute(paper="cinema_print", strength=0.6).result[0]
    value = SETTINGS["Look"].execute(preset="nordic", strength=0.7, stack=value).result[0]
    run(Render, image=picture(), stack=value, mode="render", credit_limit=2)
    (path, body), = mock.submits
    assert path == "/stacks/apply" and mock.balance == 98
    assert body["steps"][1] == {
        "type": "paper", "enabled": True, "intensity": 0.6, "params": {"paper": "vision_2383"},
    }
    assert stack.image_request(chain("PrintPaper", strength=0.0))[2] == 0


def test_effects_alone_are_one_call_at_one_credit(run, mock):
    names = EFFECTS_1_CREDIT - {"Bloom"}
    run(Render, image=picture(), stack=chain(*sorted(names)), mode="render", credit_limit=1)
    (path, body), = mock.submits
    assert path == "/film-effects/apply" and len(body["effects"]) == 6
    assert stack.image_request(chain("Bloom", "Halation"))[2] == 2


def test_same_node_twice_uses_the_last_one(caplog):
    first = chain("Grain", amount=0.1)
    twice = settings_nodes.ShotMatchGrain.execute(**{**defaults(SETTINGS["Grain"]), "amount": 0.5}, stack=first)
    assert "twice" in caplog.text
    assert [(k, s["intensity"]) for k, s in twice.result[0]] == [("grain", 0.5)]
    assert first[0][1]["intensity"] == 0.1  # the shared upstream stack is not changed


@pytest.mark.parametrize("settings", [None, (), "zero", "flicker"])
def test_empty_stack_is_free(run, mock, monkeypatch, settings):
    monkeypatch.delenv("SHOTMATCH_API_KEY")
    if settings == "zero":
        settings = chain("Grain", amount=0.0)
        settings = SETTINGS["Look"].execute(preset="nordic", strength=0.0, stack=settings).result[0]
        flat = {k: 0.0 for k in defaults(SETTINGS["Adjust"])}
        settings = SETTINGS["Adjust"].execute(**{**flat, "strength": 1.0}, stack=settings).result[0]
    if settings == "flicker":
        settings = chain("Flicker")
    image = picture()
    assert run(Render, image=image, stack=settings, mode="render", credit_limit=1) is image
    assert mock.events == [] and STATE.shown == ["0 credits for 1 image(s): nothing to apply"]


def test_cost_only_sends_nothing(run, mock, monkeypatch):
    monkeypatch.delenv("SHOTMATCH_API_KEY")
    image = picture(3)
    result = run(Render, image=image, stack=chain("Grain", "Adjust", "Lens"), mode="show cost only", credit_limit=1)
    assert result is image and mock.events == []
    assert STATE.shown == ["6 credits for 3 image(s): Lens > Adjust > Grain"] == [STATE.result[1]]


def test_info_output_after_a_paid_run(run, mock):
    look(run, picture())
    assert STATE.result[1] == "1 image(s) done: 1 credit, 99 left" == STATE.shown[-1]


def test_look_ids(run, mock):
    run(Render, image=picture(), stack=chain("Look", other_preset_id=" my_preset_1 "), mode="render", credit_limit=8)
    assert mock.submits[0] == ("/presets/my_preset_1/apply", {"intensity": 0.7, "image_key": "images/usr_test/0"})
    with pytest.raises(ShotMatchError, match="not a preset id"):
        chain("Look", other_preset_id="../account")


def test_dust_sliders_follow_the_era_unless_set():
    assert not {"dust", "hairs", "scratches"} & set(chain("ScratchesDust")[0][1])
    assert chain("ScratchesDust", hairs=0.0)[0][1]["hairs"] == 0.0


def test_minidv_uses_the_camera_step():
    assert stack.image_request(chain("VHS", preset="minidv_clean"))[1]["steps"][0]["type"] == "camera"


# --- one-click look, match, LUT --------------------------------------------------------------

def test_one_click_look(run, mock):
    node = render_nodes.ShotMatchOneClickLook
    image = picture(2)
    result = run(node, image=image, **defaults(node))
    assert torch.allclose(result, 1 - image, atol=1e-6)
    assert mock.submits[0][0] == "/looks/35mm/apply" and mock.balance == 98


@pytest.mark.parametrize("method", catalog.METHODS)
def test_match(run, mock, method):
    image = picture(2)
    result = match(run, image, picture(1, 4, 5), method=method)
    assert torch.allclose(result, 1 - image, atol=1e-6)
    assert mock.balance == 98 and mock.submits[0][0] == "/match"
    assert len(mock.uploads) == 3  # the reference is uploaded once
    assert mock.submits[0][1]["reference_key"] == mock.submits[1][1]["reference_key"]


def match(run, image, reference, **changes):
    return run(Match, image=image, reference=reference, **{**defaults(Match), **changes})


def test_one_reference_per_image(run, mock):
    match(run, picture(2), picture(2, 4, 5))
    assert mock.submits[0][1]["reference_key"] != mock.submits[1][1]["reference_key"]
    with pytest.raises(ShotMatchError, match="reference has 2 images and the batch has 3"):
        match(run, picture(3), picture(2))


def test_several_references(run, mock):
    match(run, picture(), picture(1, 4, 5), reference_3=picture(1, 5, 5), blend="radial")
    path, body = mock.submits[0]
    assert path == "/match/multi" and mock.balance == 99
    assert len(body["reference_keys"]) == 2 and body["blend_mode"] == "radial"


def test_match_at_zero_is_free(run, mock):
    image = picture()
    assert match(run, image, image, strength=0.0) is image and mock.events == []


LUT = render_nodes.ShotMatchExportLUT


def test_export_lut(run, mock):
    file = run(LUT, before=picture(), after=1 - picture(), filename_prefix="ShotMatch/look")
    assert file.endswith("look_00001_.cube") and "LUT_3D_SIZE" in open(file).read()
    assert len(mock.submits) == 1


def test_export_lut_refusals(run, mock):
    with pytest.raises(ShotMatchError, match="same size"):
        run(LUT, before=picture(), after=picture(1, 5, 5), filename_prefix="a")
    with pytest.raises(Exception, match="outside"):
        run(LUT, before=picture(), after=picture(), filename_prefix="../a")
    assert mock.events == []
    mock.submit_answers = [(403, {"error": "This feature requires a paid plan"}, {})]
    with pytest.raises(ShotMatchError, match="403.*paid plan"):
        run(LUT, before=picture(), after=picture(), filename_prefix="a")
    mock.submit_answers = [(200, {"success": False}, {})]
    with pytest.raises(ShotMatchError, match="expected file.*not sent again"):
        run(LUT, before=picture(), after=picture(), filename_prefix="a")


# --- clips ---------------------------------------------------------------------------------

Clip = render_nodes.ShotMatchRenderClip


class FakeVideo:
    def __init__(self, seconds=4.2, saved=None, long_edge=1920, rate=30):
        self.seconds, self.saved, self.metadata = seconds, saved or seconds, None
        self.long_edge, self.rate = long_edge, rate

    def get_dimensions(self):
        return 100, self.long_edge

    def get_frame_rate(self):
        return self.rate

    def get_duration(self):
        return self.seconds

    def save_to(self, path, format, metadata):
        self.metadata = metadata
        assert format == "mp4"
        with open(path, "wb") as file:
            file.write(b"clip|%f|%d|%d|" % (self.saved, self.long_edge, self.rate))


def clip(run, video, **changes):
    return run(Clip, video=video, **{"stack": chain(*SETTINGS), **defaults(Clip), **changes})


def test_clip(run, mock):
    mock.poll_answers = ["pending", "processing"]
    video = FakeVideo()
    result = clip(run, video)
    path, body = mock.submits[0]
    assert path == "/stacks/apply-video" and body["duration"] == 4.2 and body["quality"] == "pro"
    assert body["max_credits"] == 15 and "account" not in mock.events
    assert body["video_key"].startswith("videos/")
    effects = body["steps"][-2]["params"]["effects"]
    assert body["grain_seed"] == 0 and "seed" not in effects["noise"] and "flicker" in effects
    assert open(result.path, "rb").read() == b"graded clip|4.200000|1920|30|"
    assert video.metadata == {"prompt": "", "workflow": "", "comment": ""}
    assert STATE.shown[0] == "About 5 credits for 4.2 s"
    assert [f.name for f in (STATE.folder / "temp").iterdir()] == [result.path.replace("\\", "/").split("/")[-1]]


@pytest.mark.parametrize("video, changes, message", [
    (FakeVideo(15.1), {}, "16 ShotMatch credits.*Nothing was sent"),
    (FakeVideo(10), {"quality": "perfect"}, "20 ShotMatch credits.*Nothing was sent"),
    (FakeVideo(10, saved=16), {}, "16 ShotMatch credits.*Nothing was sent"),
    (FakeVideo(91), {"credit_limit": 1000}, "up to 90 seconds"),
    (FakeVideo(), {"stack": ()}, "stack is empty"),
])
def test_clip_refused_before_upload(run, mock, video, changes, message):
    with pytest.raises(ShotMatchError, match=message):
        clip(run, video, **changes)
    assert mock.events == []


def test_clip_too_large(run, mock, monkeypatch):
    monkeypatch.setattr(render_nodes, "MAX_CLIP_BYTES", 5)
    with pytest.raises(ShotMatchError, match="limit is 1 GB"):
        clip(run, FakeVideo())
    assert mock.events == [] and list((STATE.folder / "temp").iterdir()) == []


def test_clip_cost_only(run, mock):
    video = FakeVideo(20)
    assert clip(run, video, mode="show cost only", quality="perfect") is video
    assert mock.events == [] and STATE.shown[0].startswith("About 40 credits for 20.0 s: Lens > Adjust")


@pytest.mark.parametrize("video, quality, cost, hd", [
    (FakeVideo(10, long_edge=3840), "pro", 50, 10),
    (FakeVideo(10, long_edge=3840, rate=60), "pro", 100, 10),
    (FakeVideo(10, long_edge=3840, rate=24), "perfect", 50, 20),
    (FakeVideo(2, long_edge=2113, rate=25), "pro", 9, 2),
])
def test_clip_cost_in_4k_is_by_the_frame(run, mock, video, quality, cost, hd):
    clip(run, video, mode="show cost only", quality=quality)
    assert f"{cost} credits for" in STATE.shown[0] and f"({hd} if your plan renders in 1080p)" in STATE.shown[0]
    assert mock.events == []


def test_a_little_over_1080p_is_still_hd(run, mock):
    clip(run, FakeVideo(10, long_edge=2112), mode="show cost only")
    assert STATE.shown[0].startswith("About 10 credits for 10.0 s:")


def test_4k_clip_over_the_limit_is_not_uploaded(run, mock):
    mock.plan = "Studio"
    with pytest.raises(ShotMatchError, match="50 ShotMatch credits.*in 4K.*Nothing was sent"):
        clip(run, FakeVideo(10, long_edge=3840))
    assert mock.events == ["account"]


def test_4k_clip_on_a_plan_that_renders_in_1080p(run, mock):
    clip(run, FakeVideo(10, long_edge=3840))
    assert mock.submits[0][1]["max_credits"] == 15


def test_4k_clip_within_the_limit(run, mock):
    clip(run, FakeVideo(10, long_edge=3840), credit_limit=50)
    assert "account" not in mock.events and mock.submits[0][1]["max_credits"] == 50


def test_price_refused_by_shotmatch(run, mock):
    mock.submit_answers = [(409, {"code": "price_changed", "credits_required": 40, "credits_shown": 15}, {})]
    with pytest.raises(ShotMatchError, match="costs 40 ShotMatch credits, above your credit_limit. No credit was used"):
        clip(run, FakeVideo())


def test_the_price_taken_is_the_one_of_shotmatch(run, mock):
    mock.submit_answers = [(202, {"success": True, "task_id": "video_9", "credits_required": 7}, {})]
    mock.video_9 = b"done"
    clip(run, FakeVideo())
    assert "7 credits" in STATE.shown[-1]


def test_another_limit_collects_the_same_job(run, mock):
    mock.on_submit = lambda: setattr(STATE, "cancel", True)
    with pytest.raises(Interrupted):
        clip(run, FakeVideo())
    clip(run, FakeVideo(), credit_limit=40)
    assert len(mock.submits) == 1


def test_clip_needs_a_paid_plan(run, mock):
    mock.submit_answers = [(403, {"error": "This feature requires a paid plan"}, {})]
    with pytest.raises(ShotMatchError, match="403.*paid plan"):
        clip(run, FakeVideo())


def test_cancelled_clip_is_collected_without_paying_again(run, mock):
    mock.on_submit = lambda: setattr(STATE, "cancel", True)
    with pytest.raises(Interrupted):
        clip(run, FakeVideo())
    mock.on_submit = lambda: None
    clip(run, FakeVideo())
    assert len(mock.submits) == 1 and "no new charge" in STATE.shown[-1]


# --- success -------------------------------------------------------------------------------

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
        look(run, picture(5), stack=chain("Adjust"))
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
    for node in settings_nodes.NODES + render_nodes.NODES:
        ids = [item.id for item in node.define_schema().inputs]
        assert not [i for i in ids if "key" in i or i in ("seed", "noise_seed")]


# --- preset list ---------------------------------------------------------------------------

def test_preset_list_is_refreshed_only_when_a_node_runs(run, mock):
    assert "new_mood" not in catalog.color_presets() and mock.events == []
    look(run, picture())
    look(run, picture(), grain_seed=9)
    assert mock.events.count("presets") == mock.events.count("looks") == 1
    names = catalog.color_presets()
    assert "new_mood" in names and "moonlight" in names
    assert not {"some_film_title", "era_instagram", "../bad"} & set(names)
    assert json.loads(catalog._cache_file().read_text()) == {
        "presets": ["golden_hour", "new_mood", "teal_orange"], "looks": ["new_format"],
    }
    assert catalog.looks()[-1] == "new_format"


def test_damaged_preset_cache_is_ignored(mock):
    catalog._cache_file().parent.mkdir()
    for text in ("[1, 2", "[]", '{"presets": 3}'):
        catalog._cache_file().write_text(text)
        catalog._lists = None
        assert catalog.color_presets() == catalog.FALLBACK_PRESETS and catalog.looks() == catalog.FALLBACK_LOOKS


def test_menus_match_the_published_api():
    from conftest import SPEC

    def values(schema, field):
        found = SPEC["schemas"][schema]["properties"][field]
        return found.get("enum") or next(o["enum"] for o in found["anyOf"] if "enum" in o)

    assert catalog.LENSES == values("LensParams", "preset")
    assert catalog.FILMS == values("NoiseParams", "film")
    assert catalog.FORMATS == values("NoiseParams", "gate")
    assert catalog.METHODS == values("MatchRequest", "method")
    assert list(catalog.PAPERS.values()) == values("LookApplyRequest", "paper")
    assert catalog.ERAS == values("ScratchDustParams", "preset") == values("FlickerParams", "preset")
    assert set(catalog.BLENDS) < set(values("MultiReferenceRequest", "blend_mode"))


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
