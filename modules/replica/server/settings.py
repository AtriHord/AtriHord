"""The "replica" block of config.json and its section on the settings page. The primary's address, this device's key
and the chosen folders are not settings of that kind: module_replica_primary.json (secondary.Connection)."""
DEFAULTS = {
    "enabled": True,
    "only_favorites": False,    # the chosen folders are kept in mind, not copied
    "favorites": True,          # beside the folders; no field any more, but whoever switched it off keeps it off
    "stereo": True,
    "max_gb": 50,
    "every_min": 60,
    "folder": "",               # "" = module_replica_files next to server.py
    "account": "",              # "" = the first admin
}

FIELDS = [
    {"key": "replica.enabled", "type": "bool", "label": "Keep the copies up to date"},
    {"key": "replica.only_favorites", "type": "bool", "label": "Sync only favorites",
     "help": "On: only the favorites of the account on the primary that made the key. Copies that came from chosen folders are "
             "removed from this server; the choice of folders is kept. Off: the chosen folders and the favorites."},
    {"key": "replica.stereo", "type": "bool", "label": "Copy 3D versions too",
     "help": "Needs the module 2D to 3D on both servers."},
    {"key": "replica.max_gb", "type": "int", "min": 1, "max": 100000, "unit": "GB", "label": "Space for copies",
     "help": "When it is full, favorites come first, then folders, each newest first. 2 GB of the drive always stay free."},
    {"key": "replica.every_min", "type": "int", "min": 5, "max": 10080, "unit": "min", "label": "Compare at least every",
     "help": "Most changes arrive by themselves while the primary can be reached."},
    {"key": "replica.folder", "type": "text", "label": "Folder for copies",
     "help": "Empty = inside AtriHord's folder. After a change the copies are made again there; the old ones stay on the disk."},
    {"key": "replica.account", "type": "text", "label": "Favorites go to the account",
     "help": "Empty = the first admin of this server."},
]
