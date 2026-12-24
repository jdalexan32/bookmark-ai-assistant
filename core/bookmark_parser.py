# bookmark_parser.py

import json
from typing import List, Tuple, Any

def parse_bookmarks(bookmark_data: Any) -> List[Tuple[str, str, str, str]]:
    """
    Recursively parse bookmarks from Chrome's JSON structure.
    Returns a list of tuples (id, title, url, folder_path).
    """
    bookmarks = []

    def recurse(children: Any, current_path: str):
        for child in children:
            if child.get("type") == "url":
                bookmark_id = child.get("id", "")
                title = child.get("name", "")
                url = child.get("url", "")
                # Add the current folder path context
                bookmarks.append((bookmark_id, title, url, current_path))
            elif child.get("type") == "folder" and "children" in child:
                # Append this folder's name to the path
                new_path = current_path + "/" + child.get("name", "") if current_path else child.get("name", "")
                recurse(child["children"], new_path)

    if "roots" in bookmark_data:
        for root_key in bookmark_data["roots"]:
            root = bookmark_data["roots"][root_key]
            if "children" in root:
                # Start with an empty path or the root folder name if you prefer
                root_name = root.get("name", "")
                recurse(root["children"], root_name)

    return bookmarks

def load_bookmarks_from_file(path: str) -> List[Tuple[str, str, str, str]]:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return parse_bookmarks(data)
