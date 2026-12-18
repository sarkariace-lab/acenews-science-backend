"""Compatibility adapter. Only reviewed category terms can reach Pexels."""
from acenews import config,media

def fetch_image(query,pexels_key,session,used_ids=None,timeout=15):
    for cat,terms in config.QUERIES.items():
        if query in terms:
            for image in media.search(cat):
                if used_ids is not None:
                    if image["photo_id"] in used_ids:continue
                    used_ids.add(image["photo_id"])
                return image
    return None
