"""Build evidence-based category6 corrections; execution/backup is a separate operation."""
import copy
import datetime
import hashlib
from bson import json_util

REQUESTED_EXTERNAL_IDS = {5, 6, 8, 16, 17, 19, 21, 24, 25, 34, 33, 35, 83, 84, 97}


def digest(value):
    return hashlib.sha256(json_util.dumps(value, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()


def refresh_frozen_annotations(frozen, live):
    """Keep latest saved edits only when every category decision is unchanged."""
    by_id = {row['_id']: row for row in live}
    refreshed, differences = [], []
    for previous in frozen:
        current = by_id.get(previous['_id'])
        if current is None:
            raise ValueError('A frozen annotation was removed')
        if digest(current) != digest(previous):
            for field in ('_id', 'image_id', 'dataset_id', 'category_id', 'deleted'):
                if (field in current) != (field in previous) or current.get(field) != previous.get(field):
                    raise ValueError('Annotation identity/category/deletion changed: ' + str(previous['_id']))
            old_meta, new_meta = previous.get('metadata'), current.get('metadata')
            if (not isinstance(old_meta, dict) or not isinstance(new_meta, dict)
                    or digest(old_meta.get('category_review')) != digest(new_meta.get('category_review'))):
                raise ValueError('Saved category provenance changed: ' + str(previous['_id']))
            fields = []
            for key in sorted(set(previous) | set(current)):
                if ((key in previous) != (key in current)
                        or digest(previous.get(key)) != digest(current.get(key))):
                    fields.append({'field': key, 'before': copy.deepcopy(previous.get(key)),
                                   'after': copy.deepcopy(current.get(key))})
            differences.append({'annotationId': previous['_id'], 'imageId': current['image_id'],
                                'categoryDecisionUnchanged': True, 'changes': fields,
                                'beforeHash': digest(previous), 'afterHash': digest(current)})
        refreshed.append(copy.deepcopy(current))
    return refreshed, differences


def correction_plan(catalog, annotations, batch_id, timestamp=None):
    """Only repair an exact, saved source -> current parent transition.

    Shared parent names, image IDs and historical category IDs alone never identify
    a source. Original (unreviewed), deleted and already-correct boxes stay intact.
    """
    timestamp = timestamp or datetime.datetime.now(datetime.timezone.utc).isoformat()
    sources = {row['id']: row for row in catalog['sourceCategories']}
    targets = {row['id']: row for row in catalog['targetCategories']}
    mappings = {row['sourceCategoryId']: row for row in catalog['mappings']}
    changes = []
    for annotation in annotations:
        if annotation.get('deleted'):
            continue
        metadata = annotation.get('metadata')
        prior = metadata.get('category_review') if isinstance(metadata, dict) else None
        if not isinstance(prior, dict):
            continue
        source = sources.get(prior.get('original_category_id'))
        if not source or not set(source.get('externalIds', [source['id']])) & REQUESTED_EXTERNAL_IDS:
            continue
        if prior.get('original_category_name') != source['name']:
            continue
        external = prior.get('original_external_category_ids')
        if external is not None and set(external) != set(source.get('externalIds', [source['id']])):
            continue
        mapping = mappings.get(source['id'])
        if not mapping or mapping.get('requiresChoice'):
            continue
        target = targets[mapping['targetCategoryId']]
        current = targets.get(annotation['category_id'])
        if (not current or not target.get('managedKey', '').startswith('6:')
                or not current.get('managedKey', '').startswith('5:')
                or current['name'] != target.get('parentName')
                or prior.get('target_category_id') != annotation['category_id']):
            continue
        history = prior.get('history', [])
        if not isinstance(history, list):
            raise ValueError('Existing correction history is not an array')
        updated = copy.deepcopy(annotation)
        previous_entry = {key: copy.deepcopy(value) for key, value in prior.items() if key != 'history'}
        updated['metadata']['category_review'].update(
            previous_category_id=annotation['category_id'], target_category_id=target['id'],
            catalog_version=catalog['version'], changed_by='system:category6-history-repair',
            changed_at=timestamp, repair_batch_id=batch_id,
            repair_reason='Saved original category maps to category6; replace its previously assigned parent',
            history=copy.deepcopy(history) + [previous_entry])
        updated['category_id'] = target['id']
        changes.append({'annotationId': annotation['_id'], 'imageId': annotation['image_id'],
                        'externalIds': source.get('externalIds', [source['id']]),
                        'beforeHash': digest(annotation), 'afterHash': digest(updated),
                        'before': copy.deepcopy(annotation), 'after': updated})
    return changes
