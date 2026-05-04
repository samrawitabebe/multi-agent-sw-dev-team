from models import PatchSet


def merge_patches(prev: PatchSet, new: PatchSet) -> PatchSet:
    merged_added = dict(prev.added)
    merged_modified = dict(prev.modified)
    merged_deleted = list(prev.deleted)

    for path, content in new.added.items():
        if path in merged_deleted:
            merged_deleted.remove(path)
        if path in merged_modified:
            merged_modified[path] = content
        else:
            merged_added[path] = content

    for path, content in new.modified.items():
        if path in merged_deleted:
            merged_deleted.remove(path)
        if path in merged_added:
            merged_added[path] = content
        else:
            merged_modified[path] = content

    for path in new.deleted:
        merged_added.pop(path, None)
        merged_modified.pop(path, None)
        if path not in merged_deleted:
            merged_deleted.append(path)

    return PatchSet(added=merged_added, modified=merged_modified, deleted=merged_deleted)
