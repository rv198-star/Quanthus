# P11 route and promotion repair v1

This isolated policy closes the already-attributed W2 routing gap for industry and
supply chain, external markets and cross-assets, and macro and policy. It operates
on a sealed route ledger and leaves the production DAG unchanged.

Required topic families are retained in the event pool when their link evidence is
complete. A material impact marker or an existing IN_POOL_NOT_PROMOTED route
promotes the item to a fixed-view card for a single required topic, or to a dynamic
event when topics cross or the item carries multiple impact markers.

Link evidence requires event_id, source, source_published_at, and content_sha256.
Any missing field produces the blocking route LINK_EVIDENCE_MISSING, before
retention or promotion is considered.

The implementation is scripts/p11_route_promotion_repair.py. Its output keeps
the original route, matched topic terms, impact markers, input digest, and Owner
binding status so the repair can be replayed from the same frozen ledger.
