"""Anomalies: changes in a source's rhythm, held for a person to review.

Detection (``detection``) watches each source's hourly event counts with the
judgements Source insights use (``app.services.activity_baseline``), and opens
an anomaly when a source spikes, goes quiet or its collection keeps failing.
Sources whose change starts at about the same time share one anomaly, so a
reviewer sees a common cause once. Nothing else is created: a reviewer
dismisses the anomaly, or makes a story or an incident from it (``records``).
Each source's watch (``watches``) holds its sensitivity and an optional mute.
HTTP adapters live in ``app.api.routes.anomalies``.
"""
