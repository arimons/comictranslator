"""서버가 지금 처리 중인 페이지 기록과, 다시 번역하기 전 결과의 보관.

화면을 새로고침하거나 다른 프로젝트로 옮겨도 서버의 번역은 계속 돈다. 화면이 그 사실을 다시 알아내고,
같은 페이지에 유료 호출이 겹쳐 나가지 않게 처리 중인 페이지를 서버가 직접 기억한다.
"""
from pathlib import Path
import shutil
import threading


class RunningPages:
    """프로젝트별로 처리 중인 페이지. 같은 페이지는 한 번에 하나의 작업만 잡을 수 있다."""

    def __init__(self):
        self._lock = threading.Lock()
        self._pages: dict[tuple[str, str], dict] = {}
        self._cancels: dict[str, set[threading.Event]] = {}

    def claim(self, session_id: str, image_id: str, kind: str, status: str = "queued") -> bool:
        with self._lock:
            key = (session_id, image_id)
            if key in self._pages:
                return False
            self._pages[key] = {"kind": kind, "status": status}
            return True

    def mark_running(self, session_id: str, image_id: str) -> None:
        with self._lock:
            if (session_id, image_id) in self._pages:
                self._pages[(session_id, image_id)]["status"] = "running"

    def release(self, session_id: str, image_id: str) -> None:
        with self._lock:
            self._pages.pop((session_id, image_id), None)

    def active(self, session_id: str) -> dict[str, dict]:
        with self._lock:
            return {image_id: dict(value) for (sid, image_id), value in self._pages.items() if sid == session_id}

    def register_batch(self, session_id: str) -> threading.Event:
        """묶음 작업 하나의 중단 표시. 끝나면 unregister_batch로 지운다."""
        event = threading.Event()
        with self._lock:
            self._cancels.setdefault(session_id, set()).add(event)
        return event

    def unregister_batch(self, session_id: str, event: threading.Event) -> None:
        with self._lock:
            events = self._cancels.get(session_id)
            if events is not None:
                events.discard(event)
                if not events:
                    self._cancels.pop(session_id, None)

    def cancel(self, session_id: str) -> int:
        """아직 시작하지 않은 페이지만 멈춘다. 이미 모델을 부른 페이지는 비용이 든 뒤라 끝까지 둔다."""
        with self._lock:
            events = list(self._cancels.get(session_id, ()))
        for event in events:
            event.set()
        return len(events)


class OutputBackup:
    """작업이 실패하면 파일들을 시작 전 상태로 되돌린다.

    보관본을 디스크에 두므로 작업 중 서버가 꺼져도 recover_all로 되살릴 수 있다.
    """

    def __init__(self, folder: Path, paths: list[Path]):
        self.folder = Path(folder)
        self.paths = [Path(path) for path in paths]

    def save(self) -> None:
        # 지난번에 중단돼 남은 보관본이 있으면 먼저 되살린다(그 뒤의 파일이 반쯤 쓰인 상태일 수 있다).
        if (self.folder / "targets.txt").exists():
            self.restore()
        self.discard()
        existing = [path for path in self.paths if path.is_file()]
        if not existing:
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        for index, path in enumerate(existing):
            shutil.copy2(path, self.folder / f"{index}.bak")
        # 목록은 복사가 모두 끝난 뒤에 쓴다. 목록이 없으면 보관이 끝나지 않은 것이라 되살리지 않는다.
        (self.folder / "targets.txt").write_text("\n".join(path.name for path in existing), encoding="utf-8")

    def restore(self) -> bool:
        """보관한 파일을 되돌린다. 보관한 것이 없으면(첫 번역) 아무것도 하지 않는다."""
        listing = self.folder / "targets.txt"
        if not listing.exists():
            return False
        by_name = {path.name: path for path in self.paths}
        names = listing.read_text(encoding="utf-8").splitlines()
        for path in self.paths:
            if path.name not in names:
                path.unlink(missing_ok=True)
        for index, name in enumerate(names):
            source = self.folder / f"{index}.bak"
            if name in by_name and source.exists():
                by_name[name].parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, by_name[name])
        self.discard()
        return True

    def discard(self) -> None:
        if self.folder.exists():
            shutil.rmtree(self.folder, ignore_errors=True)
