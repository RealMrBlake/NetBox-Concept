"""
The five copy paths: rack -> concept, concept -> concept, concept -> rack(s),
concept + concept -> one merged concept, and rack + rack -> one merged concept.
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from dcim.choices import DeviceFaceChoices, RackWidthChoices
from dcim.models import Cable, Device, Rack

from . import components
from .choices import ConceptDeviceStatusChoices, ConceptStatusChoices
from .integrations import apply_partial_width, read_partial_width, stage_partial_width
from .models import ConceptCable, ConceptDeployment, ConceptDevice, RackConcept

__all__ = (
    'clone_concept',
    'count_reusable',
    'required_permissions',
    'copy_rack_to_concept',
    'deploy_concept',
    'merge_concepts',
    'merge_racks_to_concept',
    'validate_deployment',
)

GEOMETRY_FIELDS = (
    'form_factor', 'width', 'u_height', 'starting_unit', 'desc_units', 'outer_width', 'outer_height',
    'outer_depth', 'outer_unit', 'mounting_depth', 'airflow', 'max_weight',
)


def _config():
    return settings.PLUGINS_CONFIG.get('netbox_rack_concept', {})


def _rack_geometry(rack, field):
    """A rack's own value for `field`, falling back to its rack type when left empty."""
    value = getattr(rack, field, None)
    if value in (None, '') and rack.rack_type:
        value = getattr(rack.rack_type, field, None)
    return value


#
# dcim.Rack -> RackConcept
#

@transaction.atomic
def copy_rack_to_concept(rack, name, status=ConceptStatusChoices.STATUS_DRAFT, tenant=None, tenant_group=None,
                         description='', include_devices=True, include_device_names=True,
                         override_width=None, override_u_height=None, override_starting_unit=None):
    """
    Snapshot a real rack, and optionally its contents, into a new blueprint. Passing an
    override lets the concept end up a different size than the source rack (e.g. to
    plan "what if we had a taller one"); devices that no longer fit are skipped and
    reported back as warnings rather than aborting the whole copy.

    Copied devices also get the real devices' components, and any
    cable between two of them is recreated as a ConceptCable - so the copy is cabled
    exactly like the source rack wherever both ends of a cable stayed inside it.
    Returns (concept, warnings, cable_summary), where cable_summary is
    {'copied': int, 'corrected': int, 'skipped': int}.
    """
    concept = RackConcept(
        name=name,
        status=status,
        tenant=tenant,
        tenant_group=tenant_group,
        description=description,
        rack_type=rack.rack_type,
        default_site=rack.site,
        default_location=rack.location,
        rack_role=rack.role,
        source_rack=rack,
    )
    for field in GEOMETRY_FIELDS:
        value = _rack_geometry(rack, field)
        if value not in (None, ''):
            setattr(concept, field, value)

    has_override = any(v is not None for v in (override_width, override_u_height, override_starting_unit))
    if has_override:
        # The concept's own geometry fields are ignored on deploy as long as rack_type
        # is set (NetBox derives geometry from the type). Since the override is the
        # whole point here, it must not be silently overruled by the source's type.
        concept.rack_type = None
    if override_width:
        concept.width = override_width
    if override_u_height:
        concept.u_height = override_u_height
    if override_starting_unit:
        concept.starting_unit = override_starting_unit

    concept.full_clean()
    concept.save()

    warnings = []
    cable_summary = {'copied': 0, 'corrected': 0, 'skipped': 0}
    if include_devices:
        devices = Device.objects.filter(rack=rack, position__isnull=False).select_related(
            'device_type', 'role', 'platform', 'tenant'
        )
        new_devices = []
        for device in devices:
            fraction, horizontal = read_partial_width(device)
            concept_device = ConceptDevice(
                concept=concept,
                name=(device.name or '') if include_device_names else '',
                status=ConceptDeviceStatusChoices.STATUS_EXISTING,
                device_type=device.device_type,
                role=device.role,
                platform=device.platform,
                tenant=device.tenant,
                position=device.position,
                face=device.face or DeviceFaceChoices.FACE_FRONT,
                width_fraction=fraction,
                horizontal_position=horizontal,
                serial=device.serial if include_device_names else '',
                source_device=device,
            )
            if has_override:
                try:
                    concept_device.full_clean()
                except ValidationError:
                    warnings.append(_(
                        '%(device)s (U%(position)s) does not fit in the chosen size and was left out.'
                    ) % {'device': device, 'position': device.position})
                    continue
            concept_device.save()
            new_devices.append(concept_device)

        # Recreate each real device's components, then wire up
        # whichever cables stayed entirely inside the rack being copied.
        for concept_device in new_devices:
            components.sync_from_source_device(concept_device)
        cable_summary = components.copy_cables(new_devices)

    return concept, warnings, cable_summary


#
# RackConcept + RackConcept -> RackConcept (stacked)
#

@transaction.atomic
def merge_concepts(concept_bottom, concept_top, name, status=ConceptStatusChoices.STATUS_DRAFT, tenant=None,
                   tenant_group=None, width=None, u_height=None, starting_unit=1, description=''):
    """
    Stack two blueprints into one taller one - e.g. two half-height racks combined into
    a full-height rack. concept_bottom's devices keep their position; concept_top's are
    shifted up by concept_bottom's height. Neither source concept is modified.
    Returns (merged_concept, warnings).
    """
    offset = concept_bottom.u_height
    total_height = u_height or (concept_bottom.u_height + concept_top.u_height)

    merged = RackConcept(
        name=name,
        status=status,
        tenant=tenant,
        tenant_group=tenant_group,
        description=description,
        width=width or concept_bottom.width,
        u_height=total_height,
        starting_unit=starting_unit,
        form_factor=concept_bottom.form_factor,
        airflow=concept_bottom.airflow,
        default_site=concept_bottom.default_site or concept_top.default_site,
        default_location=concept_bottom.default_location or concept_top.default_location,
        rack_role=concept_bottom.rack_role or concept_top.rack_role,
    )
    merged.full_clean()
    merged.save()

    warnings = []

    def _copy_devices(source, shift):
        for device in source.devices.all():
            concept_device = ConceptDevice(
                concept=merged,
                name=device.name,
                label=device.label,
                status=device.status,
                device_type=device.device_type,
                role=device.role,
                platform=device.platform,
                tenant=device.tenant,
                position=(device.position + shift) if device.position is not None else None,
                face=device.face or DeviceFaceChoices.FACE_FRONT,
                width_fraction=device.width_fraction,
                horizontal_position=device.horizontal_position,
                u_height=device.u_height,
                is_full_depth=device.is_full_depth,
                serial=device.serial,
                description=device.description,
                comments=device.comments,
                source_device=device.source_device,
            )
            try:
                concept_device.full_clean()
            except ValidationError:
                warnings.append(_(
                    '%(device)s from %(concept)s does not fit at its shifted position and was left out.'
                ) % {'device': device, 'concept': source})
                continue
            concept_device.save()

    _copy_devices(concept_bottom, 0)
    _copy_devices(concept_top, offset)

    return merged, warnings


#
# dcim.Rack + dcim.Rack -> RackConcept (stacked)
#

@transaction.atomic
def merge_racks_to_concept(rack_bottom, rack_top, name, status=ConceptStatusChoices.STATUS_DRAFT, tenant=None,
                           tenant_group=None, width=None, u_height=None, starting_unit=1, description='',
                           include_devices=True, include_device_names=True):
    """
    Combine two real racks directly into one new, taller blueprint - e.g. two
    half-height racks planned as one full-height rack. rack_bottom's devices keep their
    position; rack_top's are shifted up by rack_bottom's height. Neither source rack is
    modified.

    Copied devices also get the real devices' components, and any
    cable between two of them (from either rack) is recreated as a ConceptCable.
    Returns (concept, warnings, cable_summary), where cable_summary is
    {'copied': int, 'corrected': int, 'skipped': int}.
    """
    bottom_height = _rack_geometry(rack_bottom, 'u_height') or rack_bottom.u_height
    top_height = _rack_geometry(rack_top, 'u_height') or rack_top.u_height
    total_height = u_height or (bottom_height + top_height)

    concept = RackConcept(
        name=name,
        status=status,
        tenant=tenant,
        tenant_group=tenant_group,
        description=description,
        width=width or _rack_geometry(rack_bottom, 'width') or RackWidthChoices.WIDTH_19IN,
        u_height=total_height,
        starting_unit=starting_unit,
        form_factor=_rack_geometry(rack_bottom, 'form_factor') or '',
        airflow=rack_bottom.airflow or '',
        default_site=rack_bottom.site,
        default_location=rack_bottom.location,
        rack_role=rack_bottom.role,
        source_rack=rack_bottom,
    )
    concept.full_clean()
    concept.save()

    warnings = []
    new_devices = []

    def _copy_from_rack(rack, shift):
        if not include_devices:
            return
        devices = Device.objects.filter(rack=rack, position__isnull=False).select_related(
            'device_type', 'role', 'platform', 'tenant'
        )
        for device in devices:
            fraction, horizontal = read_partial_width(device)
            concept_device = ConceptDevice(
                concept=concept,
                name=(device.name or '') if include_device_names else '',
                status=ConceptDeviceStatusChoices.STATUS_EXISTING,
                device_type=device.device_type,
                role=device.role,
                platform=device.platform,
                tenant=device.tenant,
                position=device.position + shift,
                face=device.face or DeviceFaceChoices.FACE_FRONT,
                width_fraction=fraction,
                horizontal_position=horizontal,
                serial=device.serial if include_device_names else '',
                source_device=device,
            )
            try:
                concept_device.full_clean()
            except ValidationError:
                warnings.append(_(
                    '%(device)s from %(rack)s does not fit at its shifted position and was left out.'
                ) % {'device': device, 'rack': rack})
                continue
            concept_device.save()
            new_devices.append(concept_device)

    _copy_from_rack(rack_bottom, 0)
    _copy_from_rack(rack_top, bottom_height)

    for concept_device in new_devices:
        components.sync_from_source_device(concept_device)
    cable_summary = components.copy_cables(new_devices)

    return concept, warnings, cable_summary


#
# RackConcept -> RackConcept
#

@transaction.atomic
def clone_concept(concept, name, status=ConceptStatusChoices.STATUS_DRAFT, tenant=None, include_devices=True):
    """Duplicate a blueprint so variants can be built without touching the original."""
    clone = RackConcept(
        name=name,
        status=status,
        tenant=tenant or concept.tenant,
        tenant_group=concept.tenant_group,
        description=concept.description,
        comments=concept.comments,
        rack_type=concept.rack_type,
        default_site=concept.default_site,
        default_location=concept.default_location,
        rack_role=concept.rack_role,
        source_rack=concept.source_rack,
    )
    for field in GEOMETRY_FIELDS:
        setattr(clone, field, getattr(concept, field))
    clone.full_clean()
    clone.save()

    if include_devices:
        for device in concept.devices.all():
            ConceptDevice.objects.create(
                concept=clone,
                name=device.name,
                label=device.label,
                status=device.status,
                device_type=device.device_type,
                role=device.role,
                platform=device.platform,
                tenant=device.tenant,
                position=device.position,
                face=device.face or DeviceFaceChoices.FACE_FRONT,
                width_fraction=device.width_fraction,
                horizontal_position=device.horizontal_position,
                u_height=device.u_height,
                is_full_depth=device.is_full_depth,
                serial=device.serial,
                description=device.description,
                comments=device.comments,
                source_device=device.source_device,
            )

    return clone


#
# RackConcept -> dcim.Rack
#

def validate_deployment(concept, create_devices=True, skip_unnamed_devices=True):
    """
    Report what a deployment would and would not be able to create. Returned as
    (deployable_devices, warnings) so the confirmation page can show it before anything
    is written.
    """
    warnings = []
    deployable = []

    if create_devices:
        for device in concept.devices.select_related('device_type', 'role', 'source_device'):
            if device.position is None:
                warnings.append(_('%(device)s has no position and will not be created.') % {'device': device})
                continue
            if device.device_type is None:
                warnings.append(
                    _('%(device)s is reserved space without a device type and will not be created.')
                    % {'device': device}
                )
                continue
            if device.role is None:
                warnings.append(
                    _('%(device)s has no role. NetBox requires one, so it will not be created.')
                    % {'device': device}
                )
                continue
            if not device.name and skip_unnamed_devices:
                warnings.append(_('%(device)s has no name and will be skipped.') % {'device': device})
                continue
            if device.status == ConceptDeviceStatusChoices.STATUS_OPTIONAL:
                warnings.append(
                    _('%(device)s is marked optional but will be created.') % {'device': device}
                )
            deployable.append(device)

    return deployable, warnings


def required_permissions(create_devices=True, reuse_source_devices=True, create_cables=True):
    """The dcim permissions a deployment with these options needs."""
    perms = ['dcim.add_rack']
    if create_devices:
        perms.append('dcim.add_device')
        if reuse_source_devices:
            perms.append('dcim.change_device')
        if create_cables:
            perms += ['dcim.add_cable', 'dcim.change_cable', 'dcim.delete_cable']
    return perms


def count_reusable(planned, site=None):
    """How many of the deployable devices would move an existing device instead of creating one."""
    return len(match_existing_devices(planned, site)[0])


def match_existing_devices(planned, site=None):
    """
    Pick the real device each planned device takes over, as ({planned pk: Device}, warnings).
    The device it was copied from comes first. Without a usable one, an existing device
    with the same name and device type is taken, wherever it is now - preferring one at
    `site` when the name exists more than once. A real device is only ever taken once.
    """
    matches, warnings, used = {}, [], set()

    for planned_device in planned:
        if _can_reuse(planned_device) and planned_device.source_device_id not in used:
            matches[planned_device.pk] = planned_device.source_device
            used.add(planned_device.source_device_id)

    for planned_device in planned:
        if planned_device.pk in matches or not planned_device.name or planned_device.device_type_id is None:
            continue
        candidates = list(
            Device.objects.filter(name__iexact=planned_device.name, device_type=planned_device.device_type_id)
            .exclude(pk__in=used).select_related('site', 'rack')
        )
        if len(candidates) > 1 and site is not None:
            candidates = [d for d in candidates if d.site_id == site.pk] or candidates
        if len(candidates) == 1:
            matches[planned_device.pk] = candidates[0]
            used.add(candidates[0].pk)
        elif len(candidates) > 1:
            warnings.append(
                _('%(device)s matches %(count)s existing devices by name, so a new device is created.')
                % {'device': planned_device, 'count': len(candidates)}
            )

    return matches, warnings


def _can_reuse(planned_device):
    """A planned device can take over its source device only if both are the same model."""
    source = planned_device.source_device
    return source is not None and source.device_type_id == planned_device.device_type_id


def _clean_device(device, planned_device):
    """
    full_clean() a real device, but say which planned device failed and, for a name
    clash, which existing device already holds the name - NetBox's own message names neither.
    """
    try:
        device.full_clean()
    except ValidationError as exc:
        details = '; '.join(exc.messages)
        if device.name:
            clash = Device.objects.filter(
                name__iexact=device.name, site=device.site, tenant=device.tenant
            ).exclude(pk=device.pk).select_related('rack').first()
            if clash is not None:
                details = _(
                    'the name %(name)s is already used by %(device)s (rack: %(rack)s) at this site and tenant. '
                    'Rename one of them, or set a device name pattern.'
                ) % {'name': device.name, 'device': f'{clash} (ID {clash.pk})', 'rack': clash.rack or '-'}
                if clash.device_type_id != planned_device.device_type_id:
                    details += ' ' + _(
                        'It was not taken over because its device type (%(existing)s) differs from the '
                        'planned one (%(planned)s).'
                    ) % {'existing': clash.device_type, 'planned': planned_device.device_type}
                else:
                    details += ' ' + _(
                        'It was not taken over because another planned device already takes it over, or '
                        '"Reuse existing devices" is off.'
                    )
        raise ValidationError(
            _('%(device)s: %(details)s') % {'device': planned_device, 'details': details}
        )


def _place_reused_device(device, planned_device, name, rack, site, location, tenant, concept):
    """
    Move the real device a planned device was copied from into `rack` and bring it in
    line with the plan, instead of creating a duplicate. Its status, components and
    cables stay as they are; cables are reconciled afterwards.
    """
    device.name = name or device.name
    device.role = planned_device.role
    device.platform = planned_device.platform
    device.site = site
    device.location = location
    device.rack = rack
    device.position = planned_device.position
    device.face = planned_device.face
    device.tenant = planned_device.tenant or tenant or concept.tenant or device.tenant
    device.serial = planned_device.serial or device.serial
    device.description = planned_device.description or device.description
    stage_partial_width(device, planned_device)
    _clean_device(device, planned_device)
    device.save()
    apply_partial_width(device, planned_device, reset=True)
    return device


def _deploy_cables(concept, device_map, reused_devices):
    """
    Turn the concept's cables into real cables between the devices in `device_map`
    ({concept device pk: real Device}). Real cables already on reused devices are taken
    over when they match a planned cable, removed when the plan cables either of their
    ports differently or drops a cable between two deployed devices, and kept (with a
    warning) when they lead to a device outside the deployment on a port the plan
    leaves free. Returns (summary, warnings).
    """
    summary = {'created': 0, 'kept': 0, 'removed': 0, 'skipped': 0}
    warnings = []
    if not device_map:
        return summary, warnings

    real_devices = list(device_map.values())
    deployed_ids = {device.pk for device in real_devices}

    def real_ports():
        lookup = {}
        for component_type, model in components.CABLED_MODELS:
            for port in model.objects.filter(device__in=real_devices):
                lookup[(port.device_id, component_type, port.name)] = port
        return lookup

    def key(port):
        return type(port), port.pk

    # Resolve every planned cable to the two real ports it connects.
    lookup = real_ports()
    planned = []
    concept_cables = ConceptCable.objects.filter(termination_a__device__concept=concept).select_related(
        'termination_a', 'termination_b'
    )
    for concept_cable in concept_cables:
        ends = []
        for end in (concept_cable.termination_a, concept_cable.termination_b):
            device = device_map.get(end.device_id)
            if device is None:
                # The device itself was not deployed; already reported as such.
                break
            port = lookup.get((device.pk, end.component_type, end.name))
            if port is None:
                warnings.append(
                    _('Cable %(cable)s not created: %(device)s has no port %(port)s.')
                    % {'cable': concept_cable, 'device': device, 'port': end.name}
                )
                break
            ends.append(port)
        if len(ends) != 2:
            summary['skipped'] += 1
            continue
        planned.append((concept_cable, ends[0], ends[1]))

    planned_pairs = {frozenset((key(a), key(b))): concept_cable for concept_cable, a, b in planned}
    planned_ports = {key(port) for __, a, b in planned for port in (a, b)}

    # Reconcile the cables the reused devices brought with them.
    satisfied = set()
    cable_ids = set()
    for __, model in components.CABLED_MODELS:
        cable_ids.update(
            model.objects.filter(device__in=reused_devices, cable__isnull=False).values_list('cable_id', flat=True)
        )
    for cable in Cable.objects.filter(pk__in=cable_ids).prefetch_related('terminations'):
        terminations = [ct.termination for ct in cable.terminations.all()]
        a_ends = [ct.termination for ct in cable.terminations.all() if ct.cable_end == 'A']
        b_ends = [ct.termination for ct in cable.terminations.all() if ct.cable_end == 'B']
        pair = frozenset((key(a_ends[0]), key(b_ends[0]))) if len(a_ends) == 1 and len(b_ends) == 1 else None

        if pair in planned_pairs and pair not in satisfied:
            concept_cable = planned_pairs[pair]
            cable.status = concept_cable.status
            cable.type = concept_cable.type
            cable.color = concept_cable.color
            cable.label = concept_cable.label or cable.label
            cable.description = concept_cable.description or cable.description
            cable.save()
            satisfied.add(pair)
            summary['kept'] += 1
            continue

        conflicts = any(key(t) in planned_ports for t in terminations)
        internal = all(getattr(t, 'device_id', None) in deployed_ids for t in terminations)
        if conflicts or internal:
            cable.delete()
            summary['removed'] += 1
        else:
            warnings.append(
                _('Cable %(cable)s leads to a device outside the deployment and was kept.') % {'cable': cable}
            )

    # Create whatever is still missing, against fresh port objects.
    lookup = {key(port): port for port in real_ports().values()}
    for concept_cable, a, b in planned:
        pair = frozenset((key(a), key(b)))
        if pair in satisfied:
            continue
        cable = Cable(
            a_terminations=[lookup[key(a)]],
            b_terminations=[lookup[key(b)]],
            status=concept_cable.status,
            type=concept_cable.type,
            color=concept_cable.color,
            label=concept_cable.label,
            description=concept_cable.description,
            comments=concept_cable.comments,
        )
        try:
            cable.full_clean()
        except ValidationError as exc:
            warnings.append(
                _('Cable %(cable)s not created: %(error)s') % {'cable': concept_cable, 'error': '; '.join(exc.messages)}
            )
            summary['skipped'] += 1
            continue
        cable.save()
        satisfied.add(pair)
        summary['created'] += 1

    return summary, warnings


@transaction.atomic
def deploy_concept(concept, rack_names, site, location=None, tenant=None, create_devices=True,
                   device_name_pattern='', skip_unnamed_devices=True, user=None,
                   reuse_source_devices=True, create_cables=True):
    """
    Materialise the blueprint as one real rack per name in `rack_names`.

    With reuse_source_devices, a planned device that was copied from a real device (or,
    failing that, shares name and device type with exactly one) is deployed by moving that very device into the first rack and adapting it, rather than
    by creating a duplicate; its cables are taken over where the plan still wants them.
    Later racks get new devices. With create_cables, the concept's cables become real
    cables.

    Returns (racks, created_devices, reused_devices, warnings, cable_summary).
    """
    config = _config()
    rack_status = config.get('deployed_rack_status', 'planned')
    device_status = config.get('deployed_device_status', 'planned')

    planned, warnings = validate_deployment(concept, create_devices, skip_unnamed_devices)
    matches = {}
    if reuse_source_devices:
        matches, match_warnings = match_existing_devices(planned, site)
        warnings.extend(match_warnings)

    racks = []
    created_devices = []
    reused_devices = []
    cable_summary = {'created': 0, 'kept': 0, 'removed': 0, 'skipped': 0}

    for rack_name in rack_names:
        rack = Rack(
            name=rack_name,
            site=site,
            location=location,
            tenant=tenant or concept.tenant,
            status=rack_status,
            role=concept.rack_role,
            description=concept.description,
            comments=concept.comments,
        )
        if concept.rack_type:
            # Let NetBox derive the geometry from the rack type rather than fighting it.
            rack.rack_type = concept.rack_type
        else:
            for field in GEOMETRY_FIELDS:
                setattr(rack, field, getattr(concept, field))
        rack.full_clean()
        rack.save()
        racks.append(rack)

        device_map = {}
        reused_here = []

        def name_for(planned_device):
            name = planned_device.name
            if name and device_name_pattern:
                name = device_name_pattern.format(rack=rack_name, name=planned_device.name)
            return name

        # Existing devices first, and only into the first rack: each can end up in one rack only.
        for planned_device in planned:
            existing = matches.pop(planned_device.pk, None)
            if existing is None:
                continue
            device = _place_reused_device(
                existing, planned_device, name_for(planned_device), rack, site, location, tenant, concept
            )
            device_map[planned_device.pk] = device
            reused_here.append(device)

        for planned_device in planned:
            if planned_device.pk in device_map:
                continue
            device = Device(
                name=name_for(planned_device) or None,
                device_type=planned_device.device_type,
                role=planned_device.role,
                platform=planned_device.platform,
                site=site,
                location=location,
                rack=rack,
                position=planned_device.position,
                face=planned_device.face,
                status=device_status,
                tenant=planned_device.tenant or tenant or concept.tenant,
                serial=planned_device.serial,
                description=planned_device.description,
            )
            stage_partial_width(device, planned_device)
            _clean_device(device, planned_device)
            device.save()
            apply_partial_width(device, planned_device)
            device_map[planned_device.pk] = device
            created_devices.append(device)

        reused_devices.extend(reused_here)

        if create_cables:
            rack_cables, cable_warnings = _deploy_cables(concept, device_map, reused_here)
            warnings.extend(cable_warnings)
            for field, value in rack_cables.items():
                cable_summary[field] += value

        ConceptDeployment.objects.create(
            concept=concept,
            rack=rack,
            rack_name=rack_name,
            device_count=len(device_map),
            user=user if user and user.is_authenticated else None,
        )

    return racks, created_devices, reused_devices, warnings, cable_summary
