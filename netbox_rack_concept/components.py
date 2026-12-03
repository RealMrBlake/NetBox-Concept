"""
Populate a planned device's components from its device type's templates - interfaces,
ports, and the front/rear pass-through mapping - so a concept device with a device type
can be cabled exactly like a real one. A device type's own component templates are the
single source of truth here; nothing about this is specific to any particular role, so
a "Patchpanel"-role device gets correct front/rear pass-through behaviour simply because
that's what its device type's templates already describe - the same as a real device.

Placeholder devices without a device type have no templates to sync from; their
components, if any, have to be added by hand.
"""
from django.core.exceptions import ValidationError
from django.db import transaction

from dcim.models import Cable, ConsolePort, ConsoleServerPort, FrontPort, Interface, PowerOutlet, PowerPort, RearPort

from .choices import ConceptComponentTypeChoices
from .models import ConceptCable, ConceptComponent, ConceptPortMapping

__all__ = ('copy_cables', 'restore_cabling', 'sync_components', 'sync_from_source_device')

# Needed to run restore_cabling
RESTORE_PERMISSIONS = (
    'netbox_rack_concept.add_conceptcomponent',
    'netbox_rack_concept.add_conceptcable',
    'netbox_rack_concept.change_conceptcable',
)

# (our component type, the real dcim model that can terminate a real cable)
CABLED_MODELS = (
    (ConceptComponentTypeChoices.TYPE_INTERFACE, Interface),
    (ConceptComponentTypeChoices.TYPE_CONSOLE_PORT, ConsolePort),
    (ConceptComponentTypeChoices.TYPE_CONSOLE_SERVER_PORT, ConsoleServerPort),
    (ConceptComponentTypeChoices.TYPE_POWER_PORT, PowerPort),
    (ConceptComponentTypeChoices.TYPE_POWER_OUTLET, PowerOutlet),
    (ConceptComponentTypeChoices.TYPE_FRONT_PORT, FrontPort),
    (ConceptComponentTypeChoices.TYPE_REAR_PORT, RearPort),
)

# (our component type, DeviceType's reverse accessor for that template queryset)
TEMPLATE_SOURCES = (
    (ConceptComponentTypeChoices.TYPE_INTERFACE, 'interfacetemplates'),
    (ConceptComponentTypeChoices.TYPE_CONSOLE_PORT, 'consoleporttemplates'),
    (ConceptComponentTypeChoices.TYPE_CONSOLE_SERVER_PORT, 'consoleserverporttemplates'),
    (ConceptComponentTypeChoices.TYPE_POWER_PORT, 'powerporttemplates'),
    (ConceptComponentTypeChoices.TYPE_POWER_OUTLET, 'poweroutlettemplates'),
    (ConceptComponentTypeChoices.TYPE_FRONT_PORT, 'frontporttemplates'),
    (ConceptComponentTypeChoices.TYPE_REAR_PORT, 'rearporttemplates'),
)


# The same, for the reverse accessors of a real dcim.Device
DEVICE_SOURCES = (
    (ConceptComponentTypeChoices.TYPE_INTERFACE, 'interfaces'),
    (ConceptComponentTypeChoices.TYPE_CONSOLE_PORT, 'consoleports'),
    (ConceptComponentTypeChoices.TYPE_CONSOLE_SERVER_PORT, 'consoleserverports'),
    (ConceptComponentTypeChoices.TYPE_POWER_PORT, 'powerports'),
    (ConceptComponentTypeChoices.TYPE_POWER_OUTLET, 'poweroutlets'),
    (ConceptComponentTypeChoices.TYPE_FRONT_PORT, 'frontports'),
    (ConceptComponentTypeChoices.TYPE_REAR_PORT, 'rearports'),
)


def _sync(concept_device, source, accessors):
    """
    Create whichever of source's components (source being a DeviceType or a Device)
    don't exist on the concept device yet, and mirror its front/rear port mapping.
    """
    # Names are only unique per component type, exactly as in dcim.
    existing = {(c.component_type, c.name): c for c in concept_device.components.all()}
    created = 0

    for component_type, accessor in accessors:
        for original in getattr(source, accessor).all():
            key = (component_type, original.name)
            if key in existing:
                continue
            existing[key] = ConceptComponent.objects.create(
                device=concept_device,
                component_type=component_type,
                name=original.name,
                label=original.label,
                port_type=getattr(original, 'type', '') or '',
                positions=getattr(original, 'positions', 1) or 1,
                color=getattr(original, 'color', '') or '',
            )
            created += 1

    # Versions before 0.2.7 mapped a front port onto itself when the rear port had the
    # same name. Drop those so the correct mapping can take their place.
    mappings = ConceptPortMapping.objects.filter(front_component__device=concept_device)
    mappings.exclude(
        front_component__component_type=ConceptComponentTypeChoices.TYPE_FRONT_PORT,
        rear_component__component_type=ConceptComponentTypeChoices.TYPE_REAR_PORT,
    ).delete()

    used_front, used_rear = set(), set()
    for mapping in mappings.all():
        used_front.add((mapping.front_component_id, mapping.front_position))
        used_rear.add((mapping.rear_component_id, mapping.rear_position))

    mappings_created = 0
    for mapping in source.port_mappings.select_related('front_port', 'rear_port').all():
        front = existing[(ConceptComponentTypeChoices.TYPE_FRONT_PORT, mapping.front_port.name)]
        rear = existing[(ConceptComponentTypeChoices.TYPE_REAR_PORT, mapping.rear_port.name)]
        front_key = (front.pk, mapping.front_port_position)
        rear_key = (rear.pk, mapping.rear_port_position)
        if front_key in used_front or rear_key in used_rear:
            continue
        ConceptPortMapping.objects.create(
            front_component=front,
            front_position=mapping.front_port_position,
            rear_component=rear,
            rear_position=mapping.rear_port_position,
        )
        used_front.add(front_key)
        used_rear.add(rear_key)
        mappings_created += 1

    return created, mappings_created


@transaction.atomic
def sync_components(concept_device):
    """
    Create whichever of the device type's components don't already exist on this
    device (matched by type and name), and mirror its front/rear port mapping. Existing
    components - and any cables already attached to them - are left untouched, so this
    is safe to re-run after adding extra components by hand or after the device type
    changes. Returns (components_created, mappings_created).
    """
    if concept_device.device_type is None:
        return 0, 0
    return _sync(concept_device, concept_device.device_type, TEMPLATE_SOURCES)


@transaction.atomic
def sync_from_source_device(concept_device):
    """
    Like sync_components, but mirrors the real device the concept device was copied
    from. Its ports can differ from the device type's templates (renamed ports, stack
    members, modules, ports added by hand), and real cables plug into the real ports.
    Falls back to the templates when the real device has no components, is gone, or the
    planned device has since been changed to another device type.
    """
    source = concept_device.source_device
    if source is None or source.device_type_id != concept_device.device_type_id:
        return sync_components(concept_device)
    if not any(getattr(source, accessor).exists() for _, accessor in DEVICE_SOURCES):
        return sync_components(concept_device)
    return _sync(concept_device, source, DEVICE_SOURCES)


def _component_key(component):
    return component.device_id, component.name


def _reattach_misplaced_cables(expected, concept_devices):
    """
    Versions before 0.2.7 looked ports up by name only, so a cable on rear port "1" could
    end up on front port "1". Move such cables to the right port. A cable only counts as
    misplaced if it's older than the port it belongs on - otherwise the right port was
    available when it was made, and it was planned that way on purpose.
    Returns the number of cables corrected.
    """
    expected_pairs = {frozenset((a.pk, b.pk)) for _, a, b in expected}
    existing = ConceptCable.objects.filter(termination_a__device__in=concept_devices).select_related(
        'termination_a', 'termination_b'
    )
    present = set()
    candidates = {}
    for cable in existing:
        pair = frozenset((cable.termination_a_id, cable.termination_b_id))
        present.add(pair)
        if pair not in expected_pairs:
            keys = frozenset((_component_key(cable.termination_a), _component_key(cable.termination_b)))
            candidates.setdefault(keys, []).append(cable)

    corrected = 0
    for _, a, b in expected:
        if frozenset((a.pk, b.pk)) in present:
            continue
        targets = {_component_key(a): a, _component_key(b): b}
        for cable in candidates.get(frozenset(targets), []):
            if len(targets) != 2:
                continue
            new_a = targets[_component_key(cable.termination_a)]
            new_b = targets[_component_key(cable.termination_b)]
            moved = [
                new for old, new in ((cable.termination_a, new_a), (cable.termination_b, new_b)) if old.pk != new.pk
            ]
            if not all(cable.created and new.created and cable.created < new.created for new in moved):
                continue
            cable.snapshot()
            cable.termination_a, cable.termination_b = new_a, new_b
            try:
                cable.full_clean()
            except ValidationError:
                # The right port is taken by another planned cable; leave both alone.
                cable.refresh_from_db()
                continue
            cable.save()
            candidates[frozenset(targets)].remove(cable)
            corrected += 1
            break

    return corrected


@transaction.atomic
def copy_cables(concept_devices):
    """
    Recreate, as ConceptCables, every real cable whose both ends sit on one of the
    given concept devices' source devices (i.e. cables internal to whatever rack(s)
    were imported). A cable reaching a device outside that set can't be represented
    here - the other end isn't part of the concept - and is skipped, along with any
    multi-termination trunk cable, which ConceptCable's plain point-to-point model
    can't hold, and any cable whose port is already planned differently. Only devices
    whose components have already been synced (see sync_from_source_device) can have
    their cables copied. Safe to re-run: cables already present are left alone.
    Returns {'copied': int, 'corrected': int, 'skipped': int}.
    """
    summary = {'copied': 0, 'corrected': 0, 'skipped': 0}
    device_map = {}
    for concept_device in concept_devices:
        if concept_device.source_device_id:
            # A merged concept can hold the same real device twice; cable the first one.
            device_map.setdefault(concept_device.source_device_id, concept_device)
    if not device_map:
        return summary

    component_lookup = {
        (component.device_id, component.component_type, component.name): component
        for component in ConceptComponent.objects.filter(device__in=device_map.values())
    }

    cable_ids = set()
    for _, model in CABLED_MODELS:
        cable_ids.update(
            model.objects.filter(device_id__in=device_map, cable_id__isnull=False)
            .values_list('cable_id', flat=True)
        )

    component_types = {model: component_type for component_type, model in CABLED_MODELS}

    def find_component(termination):
        concept_device = device_map.get(getattr(termination, 'device_id', None))
        if concept_device is None:
            # Reaches a device outside the set being copied.
            return None
        return component_lookup.get((concept_device.pk, component_types.get(type(termination)), termination.name))

    expected = []
    for cable in Cable.objects.filter(pk__in=cable_ids).prefetch_related('terminations'):
        a_ends = [ct.termination for ct in cable.terminations.all() if ct.cable_end == 'A']
        b_ends = [ct.termination for ct in cable.terminations.all() if ct.cable_end == 'B']
        if len(a_ends) != 1 or len(b_ends) != 1:
            # A multi-termination trunk cable - not something a point-to-point
            # ConceptCable can represent.
            summary['skipped'] += 1
            continue
        component_a, component_b = find_component(a_ends[0]), find_component(b_ends[0])
        if not (component_a and component_b):
            summary['skipped'] += 1
            continue
        expected.append((cable, component_a, component_b))

    # First, so that the ports these cables wrongly occupied are free again below.
    summary['corrected'] = _reattach_misplaced_cables(expected, list(device_map.values()))

    present = {
        frozenset(pair) for pair in ConceptCable.objects.filter(
            termination_a__device__in=device_map.values()
        ).values_list('termination_a_id', 'termination_b_id')
    }
    for cable, component_a, component_b in expected:
        if frozenset((component_a.pk, component_b.pk)) in present:
            continue
        concept_cable = ConceptCable(
            termination_a=component_a,
            termination_b=component_b,
            status=cable.status,
            type=cable.type or '',
            color=cable.color or '',
            label=cable.label,
        )
        try:
            concept_cable.full_clean()
        except ValidationError:
            summary['skipped'] += 1
            continue
        concept_cable.save()
        summary['copied'] += 1

    return summary


@transaction.atomic
def restore_cabling(concept):
    """
    Bring an existing concept's cabling in line with the real devices it was copied
    from: add missing components, correct misplaced cables and add missing ones.
    Returns the same summary as copy_cables.
    """
    concept_devices = list(
        concept.devices.filter(source_device__isnull=False)
        .select_related('device_type', 'source_device').order_by('pk')
    )
    for concept_device in concept_devices:
        sync_from_source_device(concept_device)
    return copy_cables(concept_devices)
