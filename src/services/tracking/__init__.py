"""
Visibility and fleet-safety features built on top of LocationLog:
geofence milestones, ETA, route deviation / unusual stop alerts and driver scorecards.

Entry points:
    pipeline.process_new_locations(db)          -> called by the GPS tracker job after each insert
    eta.estimate_eta(db, ship_item)             -> ETA for one ship item
    scorecard.compute_trip_score(db, item_id)   -> driver score for a delivered trip
    hooks.on_ship_item_picked_up / on_ship_item_delivered -> call from ship_item endpoints
    geofences.seed_default_geofences(db)        -> corridor geofences (idempotent)
"""
