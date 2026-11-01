"""Conservative transitive impact within declared plan dependencies, not story memory."""
from collections import defaultdict, deque


def _graph(content):
    nodes={};edges=defaultdict(set)
    for kind in ('directions','arcs','chapters'):
        for node in content[kind]: nodes[node['id']]={'kind':kind,**node}
    for chapter in content['chapters']:
        for source in [chapter['arc_id'],*chapter['depends_on']]: edges[source].add(chapter['id'])
    for unit in content.get('story_units',[]):
        key='story-unit:'+unit['unit']['id']
        nodes[key]={'kind':'story_units','id':key,'title':unit['unit']['title'],**unit}
        for chapter in unit['chapter_ids']:edges[key].add(chapter)
    chosen=content['chosen_direction_id']
    if chosen:
        for arc in content['arcs']: edges[chosen].add(arc['id'])
    extension=content.get('longform') or {}
    for volume in extension.get('volumes',[]):
        nodes[volume['id']]={'kind':'volumes',**volume}
        for arc in volume['arc_ids']: edges[volume['id']].add(arc)
    for subplot in extension.get('subplots',[]):
        nodes[subplot['id']]={'kind':'subplots',**subplot}
        for trigger in subplot['triggers']:
            edges[subplot['id']].add(trigger['chapter_id'])
            for source in trigger['setup_chapter_ids']: edges[source].add(trigger['chapter_id'])
    return nodes,edges


def compare_plans(before,after):
    old,old_edges=_graph(before);new,new_edges=_graph(after)
    direct={key for key in old.keys()|new.keys() if old.get(key)!=new.get(key)}
    global_changed=any(before[key]!=after[key] for key in
        ('audience','chosen_direction_id','protected_constraints','unresolved'))
    if global_changed: direct.update(old);direct.update(new)
    impacted=set(direct);queue=deque(direct)
    while queue:
        key=queue.popleft()
        for target in old_edges.get(key,set())|new_edges.get(key,set()):
            if target not in impacted: impacted.add(target);queue.append(target)
    def describe(keys):
        return [{'id':key,'kind':(new.get(key) or old[key])['kind'],
            'title':(new.get(key) or old[key])['title'],
            'position':(new.get(key) or old[key]).get('position'),
            'removed':key not in new} for key in sorted(keys)]
    return {'direct':describe(direct),'dependent':describe(impacted-direct),
        'unaffected_count':len((old.keys()|new.keys())-impacted),'global_constraints_changed':global_changed}
