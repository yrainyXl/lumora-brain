"""APNs payload contract: routing id present, personal content never sent."""

from __future__ import annotations

import json

from app.notify.push import APNsClient


def test_payload_carries_only_reminder_id_and_generic_text():
    payload = APNsClient.payload(
        {
            "id": "rem_test",
            "kind": "ai",
            "title": "敏感标题",
            "body": "敏感正文",
            "reason": "敏感原因",
        }
    )
    assert payload["reminder_id"] == "rem_test"
    assert payload["aps"]["alert"]["title"] == "Lumora"
    assert payload["aps"]["alert"]["body"] == "你有新的提醒，打开查看详情"
    serialized = json.dumps(payload, ensure_ascii=False)
    assert "敏感" not in serialized
