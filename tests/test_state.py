import json
import time

from lumipod2ns.state import BridgeState


def test_round_trip_save_load(tmp_path):
    path = tmp_path / "state.json"
    state = BridgeState(
        seen_treatment_ids={"lumipod-ev-1", "lumipod-ev-2"},
        seen_front_record_ids=["front-1", "front-2"],
        first_run_epoch_ms=1798783200000,
        token="session-token",
    )

    state.save(str(path))
    loaded = BridgeState.load(str(path))

    assert loaded.seen_treatment_ids == {"lumipod-ev-1", "lumipod-ev-2"}
    assert loaded.seen_front_record_ids == ["front-1", "front-2"]
    assert loaded.first_run_epoch_ms == 1798783200000
    assert loaded.token == "session-token"
    assert list(tmp_path.iterdir()) == [path]


def test_missing_file_returns_fresh_state_with_first_run(tmp_path):
    path = tmp_path / "missing.json"
    before = int(time.time() * 1000)

    state = BridgeState.load(str(path))

    after = int(time.time() * 1000)
    assert before <= state.first_run_epoch_ms <= after
    assert state.seen_treatment_ids == set()
    assert state.seen_front_record_ids == []
    assert state.token is None
    assert not path.exists()


def test_load_missing_file_accepts_injected_now(tmp_path):
    state = BridgeState.load(str(tmp_path / "missing.json"), now_ms=1798000000000)
    assert state.first_run_epoch_ms == 1798000000000


def test_treatment_ids_capped_drop_oldest(tmp_path):
    path = tmp_path / "state.json"
    state = BridgeState.load(str(path))
    for index in range(5001):
        state.seen_treatment_ids.add(f"t{index}")

    assert len(state.seen_treatment_ids) == 5000
    state.save(str(path))
    loaded = BridgeState.load(str(path))

    assert len(loaded.seen_treatment_ids) == 5000
    assert "t0" not in loaded.seen_treatment_ids
    assert "t1" in loaded.seen_treatment_ids
    assert "t5000" in loaded.seen_treatment_ids
    persisted = json.loads(path.read_text())
    assert persisted["seen_treatment_ids"][0] == "t1"
    assert persisted["seen_treatment_ids"][-1] == "t5000"


def test_load_trims_oversized_treatment_list(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(
        json.dumps(
            {
                "seen_treatment_ids": [f"t{index}" for index in range(5004)],
                "seen_front_record_ids": [],
                "first_run_epoch_ms": 1798783200000,
                "token": None,
            }
        )
    )

    loaded = BridgeState.load(str(path))

    assert len(loaded.seen_treatment_ids) == 5000
    assert "t0" not in loaded.seen_treatment_ids
    assert "t3" not in loaded.seen_treatment_ids
    assert "t4" in loaded.seen_treatment_ids
    assert "t5003" in loaded.seen_treatment_ids


def test_front_record_ids_capped_fifo(tmp_path):
    path = tmp_path / "state.json"
    state = BridgeState.load(str(path))
    state.seen_front_record_ids.extend(f"f{index}" for index in range(2005))

    state.save(str(path))
    loaded = BridgeState.load(str(path))

    assert len(loaded.seen_front_record_ids) == 2000
    assert loaded.seen_front_record_ids[0] == "f5"
    assert loaded.seen_front_record_ids[-1] == "f2004"
    persisted = json.loads(path.read_text())
    assert persisted["seen_front_record_ids"] == loaded.seen_front_record_ids
