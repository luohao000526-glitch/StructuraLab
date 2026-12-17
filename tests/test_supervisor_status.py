from scripts import manage


def test_supervisor_status_tracks_live_lock_not_old_file(tmp_path, monkeypatch):
    monkeypatch.setattr(manage, 'RUNTIME', tmp_path)
    assert not manage.supervisor_active()
    handle = manage.acquire_supervisor_lock(tmp_path / 'supervisor.lock')
    try:
        assert manage.supervisor_active()
    finally:
        handle.close()
    assert not manage.supervisor_active()


def test_stop_does_not_wait_for_stale_record(tmp_path, monkeypatch):
    monkeypatch.setattr(manage, 'RUNTIME', tmp_path)
    monkeypatch.setattr(manage, 'STATE', tmp_path / 'server.json')
    monkeypatch.setattr(manage, 'STOP', tmp_path / 'stop.json')
    manage.STATE.write_text('{"status":"running","run_id":"old"}')
    monkeypatch.setattr(manage.sys, 'argv', ['manage.py', 'stop'])
    monkeypatch.setattr(manage.time, 'sleep', lambda _: (_ for _ in ()).throw(AssertionError('unexpected wait')))
    assert manage.main() == 0
    assert not manage.STOP.exists()
