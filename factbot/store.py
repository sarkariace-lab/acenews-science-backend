"""Where finished days are saved. Firestore in production, memory for tests."""
from __future__ import annotations

import copy
import json
import logging
import os
from datetime import date, datetime, timezone, timedelta

log = logging.getLogger(__name__)


class MemoryStore:
    def __init__(self) -> None:
        self.docs: dict[str, dict] = {}

    def exists(self, day: str) -> bool:
        doc = self.docs.get(day, {})
        # Support both old is_active and new status field
        return bool(doc.get("is_active") or doc.get("status") == "published")

    def recent_facts(self, day: str, days: int) -> list[dict]:
        return _facts_from(self.docs.get(_shift(day, -i)) for i in range(1, days + 1))

    def recent_urls(self, day: str, days: int) -> set[str]:
        return urls_of(self.recent_facts(day, days))

    def save(self, day: str, payload: dict) -> None:
        self.docs[day] = payload

    def latest(self) -> str | None:
        return max((d for d in self.docs if self.exists(d)), default=None)

    def load(self, day: str) -> dict | None:
        return copy.deepcopy(self.docs.get(day))

    def save_clips(self, day: str, payload: dict) -> None:
        self.docs[day] = payload

    def cleanup_old_docs(self, day: str, keep_days: int = 60) -> None:
        """Remove day documents older than keep_days before *day*."""
        cutoff = date.fromisoformat(day) - timedelta(days=keep_days)
        to_delete = [
            d for d in list(self.docs)
            if _is_date_key(d) and date.fromisoformat(d) < cutoff
        ]
        for d in to_delete:
            del self.docs[d]
        if to_delete:
            log.info("MemoryStore: cleaned up %d old day docs (before %s)", len(to_delete), cutoff)

    def write_publication_state(self, doc: dict) -> None:
        """No-op in memory — used only for interface parity."""
        pass


class FirestoreStore:
    def __init__(self, collection: str) -> None:
        import firebase_admin
        from firebase_admin import credentials, firestore

        if not firebase_admin._apps:
            raw = os.getenv("FIREBASE_SERVICE_ACCOUNT", "").strip()
            path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
            if raw:
                cred = credentials.Certificate(json.loads(raw))
            elif path:
                cred = credentials.Certificate(path)
            else:
                raise RuntimeError(
                    "Set FIREBASE_SERVICE_ACCOUNT (JSON text) or GOOGLE_APPLICATION_CREDENTIALS (file path)."
                )
            firebase_admin.initialize_app(cred)
        db = firestore.client()
        self._col = db.collection(collection)
        self._db = db

    def _get(self, day: str) -> dict | None:
        snap = self._col.document(day).get()
        return snap.to_dict() if snap.exists else None

    def exists(self, day: str) -> bool:
        data = self._get(day)
        return bool(data and (data.get("is_active") or data.get("status") == "published"))

    def recent_facts(self, day: str, days: int) -> list[dict]:
        """The stories of the last days. Each day is read once: every read costs a download."""
        return _facts_from(self._get(_shift(day, -i)) for i in range(1, days + 1))

    def recent_urls(self, day: str, days: int) -> set[str]:
        return urls_of(self.recent_facts(day, days))

    def latest(self) -> str | None:
        """The day that the app shows when today has no stories yet."""
        newest = self._col.where("status", "==", "published").order_by("date", direction="DESCENDING").limit(1)
        return next((snap.id for snap in newest.stream()), None)

    def load(self, day: str) -> dict | None:
        self._read = self._col.document(day).get()
        return self._read.to_dict() if self._read.exists else None

    def save_clips(self, day: str, payload: dict) -> None:
        """New clips for a published day. Nothing is written if the day has changed since load()."""
        from acenews import storage
        from . import clips
        # Published pictures passed the check before, and some fields of it are no longer stored.
        self._check(payload, [c.get("image") for c in self._read.to_dict().get("facts", [])])
        path = os.environ.get("SCIENCE_BACKUP")
        if not path:
            raise ValueError("Provide SCIENCE_BACKUP to keep the old version")
        storage.backup(path, [self._read])
        new = clips.slim(payload)
        self._col.document(day).update(
            {"facts": new["facts"], "subjects": new["subjects"], "count": len(new["facts"]),
             "clips_at": datetime.now(timezone.utc)},
            option=self._db.write_option(last_update_time=self._read.update_time))

    @staticmethod
    def _check(payload: dict, published: list = ()) -> None:
        from acenews import media
        from . import clips
        for card in payload.get("facts",[]):
            image = card.get("image")
            if not card.get("quality_report",{}).get("passed") or not (media.valid(image) or image and image in published):
                raise ValueError("unguarded story")
            if card.get("video") and not clips.valid_real(card["video"]):raise ValueError("unverified video")

    def save(self, day: str, payload: dict) -> None:
        from acenews import storage
        from . import clips
        self._check(payload)
        payload = clips.slim(payload)
        ref=self._col.document(day)
        old=ref.get()
        if old.exists:
            path=os.environ.get("SCIENCE_BACKUP")
            if not path:raise ValueError("Provide SCIENCE_BACKUP for a forced overwrite")
            storage.backup(path,[old])
            ref.update(payload,option=self._db.write_option(last_update_time=old.update_time))
        else:ref.create(payload)

    def cleanup_old_docs(self, day: str, keep_days: int = 60) -> None:
        """Delete Firestore day documents older than keep_days."""
        cutoff = date.fromisoformat(day) - timedelta(days=keep_days)
        try:
            # Query docs with date field < cutoff ISO string (lexicographic works for YYYY-MM-DD)
            query = self._col.where("date", "<", cutoff.isoformat()).stream()
            count = 0
            for snap in query:
                snap.reference.delete()
                count += 1
            if count:
                log.info("FirestoreStore: deleted %d old day docs (before %s)", count, cutoff)
        except Exception as exc:  # noqa: BLE001
            log.warning("cleanup_old_docs failed: %s", exc)

    def write_publication_state(self, doc: dict) -> None:
        """Write to _publication_state/science_nightly."""
        try:
            self._db.collection("_publication_state").document("science_nightly").set(doc)
            log.info("Publication state written to _publication_state/science_nightly")
        except Exception as exc:  # noqa: BLE001
            log.warning("write_publication_state failed: %s", exc)


def _shift(day: str, delta: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=delta)).isoformat()


def _is_date_key(key: str) -> bool:
    try:
        date.fromisoformat(key)
        return True
    except ValueError:
        return False


def _facts_from(docs) -> list[dict]:
    return [fact for doc in docs for fact in (doc or {}).get("facts", [])]


def urls_of(facts) -> set[str]:
    return {fact["source_url"] for fact in facts if fact.get("source_url")}
