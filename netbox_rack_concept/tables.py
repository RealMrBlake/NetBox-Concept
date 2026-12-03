import django_tables2 as tables
from django.utils.html import format_html, format_html_join
from django.utils.translation import gettext_lazy as _

from dcim.choices import (
    ConsolePortTypeChoices, InterfaceTypeChoices, PortTypeChoices, PowerOutletTypeChoices, PowerPortTypeChoices,
)
from dcim.constants import NONCONNECTABLE_IFACE_TYPES, VIRTUAL_IFACE_TYPES, WIRELESS_IFACE_TYPES
from netbox.tables import NetBoxTable, columns
from utilities.choices import unpack_grouped_choices
from utilities.templatetags.builtins.filters import linkify, placeholder

from .choices import ConceptComponentTypeChoices
from .models import ConceptCable, ConceptComponent, ConceptDeployment, ConceptDevice, RackConcept

__all__ = (
    'ConceptCableTable',
    'ConceptComponentTable',
    'ConceptDeploymentTable',
    'ConceptDeviceEndpointTable',
    'ConceptDeviceElevationTable',
    'ConceptDevicePortTable',
    'ConceptDeviceTable',
    'RackConceptTable',
)


class RackConceptTable(NetBoxTable):
    name = tables.Column(linkify=True)
    status = columns.ChoiceFieldColumn()
    tenant_group = tables.Column(linkify=True, verbose_name=_('Tenant group'))
    tenant = tables.Column(linkify=True)
    rack_type = tables.Column(linkify=True)
    device_count = columns.LinkedCountColumn(
        viewname='plugins:netbox_rack_concept:conceptdevice_list',
        url_params={'concept_id': 'pk'},
        verbose_name=_('Devices')
    )
    utilization = columns.UtilizationColumn(
        accessor='utilization',
        orderable=False,
        verbose_name=_('Utilization')
    )
    source_rack = tables.Column(linkify=True, verbose_name=_('Copied from'))
    comments = columns.MarkdownColumn()
    tags = columns.TagColumn(url_name='plugins:netbox_rack_concept:rackconcept_list')

    class Meta(NetBoxTable.Meta):
        model = RackConcept
        fields = (
            'pk', 'id', 'name', 'status', 'tenant_group', 'tenant', 'rack_type', 'form_factor', 'width',
            'u_height', 'starting_unit', 'desc_units', 'device_count', 'utilization', 'source_rack',
            'description', 'comments', 'tags', 'created', 'last_updated',
        )
        default_columns = (
            'name', 'status', 'tenant', 'u_height', 'width', 'device_count', 'utilization', 'description',
        )


class ConceptDeviceTable(NetBoxTable):
    name = tables.Column(linkify=True, empty_values=())
    concept = tables.Column(linkify=True, verbose_name=_('Concept'))
    status = columns.ChoiceFieldColumn()
    device_type = tables.Column(linkify=True, verbose_name=_('Type'))
    manufacturer = tables.Column(
        accessor='device_type__manufacturer',
        linkify=True,
        verbose_name=_('Manufacturer')
    )
    role = columns.ColoredLabelColumn()
    platform = tables.Column(linkify=True)
    tenant = tables.Column(linkify=True)
    position = tables.Column(verbose_name=_('Position (U)'))
    # A plain column, not ChoiceFieldColumn: WidthFractionChoices carries no colours.
    width_fraction = tables.Column(
        accessor='get_width_fraction_display',
        order_by='width_fraction',
        verbose_name=_('Width')
    )
    source_device = tables.Column(linkify=True, verbose_name=_('Copied from'))
    comments = columns.MarkdownColumn()
    tags = columns.TagColumn(url_name='plugins:netbox_rack_concept:conceptdevice_list')

    class Meta(NetBoxTable.Meta):
        model = ConceptDevice
        fields = (
            'pk', 'id', 'name', 'label', 'concept', 'status', 'device_type', 'manufacturer', 'role', 'platform',
            'tenant', 'position', 'face', 'width_fraction', 'horizontal_position', 'u_height', 'is_full_depth',
            'serial', 'source_device', 'description', 'comments', 'tags', 'created', 'last_updated',
        )
        default_columns = (
            'name', 'concept', 'status', 'device_type', 'role', 'position', 'face', 'width_fraction',
        )

    def render_name(self, record):
        return record.display_label


class ConceptDeviceElevationTable(ConceptDeviceTable):
    """Device list shown on the concept detail page, without the redundant concept column."""

    class Meta(ConceptDeviceTable.Meta):
        default_columns = (
            'name', 'status', 'device_type', 'role', 'position', 'face', 'width_fraction', 'horizontal_position',
        )


class ConceptDeploymentTable(tables.Table):
    rack_name = tables.Column(verbose_name=_('Rack'))
    rack = tables.Column(linkify=True, verbose_name=_('Link'))
    device_count = tables.Column(verbose_name=_('Devices'))
    user = tables.Column(verbose_name=_('Deployed by'))
    created = columns.DateTimeColumn(verbose_name=_('Deployed'))

    class Meta:
        model = ConceptDeployment
        fields = ('rack_name', 'rack', 'device_count', 'user', 'created')
        attrs = {'class': 'table table-hover object-list'}
        empty_text = _('This concept has not been deployed yet.')


class ConceptComponentTable(NetBoxTable):
    name = tables.Column(linkify=True)
    device = tables.Column(linkify=True, verbose_name=_('Device'))
    concept = tables.Column(accessor='device__concept', linkify=True, verbose_name=_('Concept'))
    component_type = columns.ChoiceFieldColumn()
    color = columns.ColorColumn()
    connection = tables.TemplateColumn(
        template_code="""
            {% with peer=record.peer %}
              {% if peer %}
                <a href="{{ peer.device.get_absolute_url }}">{{ peer.device }}</a>
                <i class="mdi mdi-chevron-right"></i>
                <a href="{{ peer.get_absolute_url }}">{{ peer }}</a>
              {% else %}
                {{ ''|placeholder }}
              {% endif %}
            {% endwith %}
        """,
        verbose_name=_('Connection'),
        orderable=False,
        empty_values=()
    )
    connect = tables.TemplateColumn(
        template_code="""
            {% load i18n %}
            {% if not record.is_connected %}
              <a href="{% url 'plugins:netbox_rack_concept:conceptcable_add' %}?concept={{ record.device.concept_id }}&amp;termination_a_device={{ record.device_id }}&amp;termination_a={{ record.pk }}"
                 class="btn btn-sm btn-primary">{% trans "Connect" %}</a>
            {% endif %}
        """,
        verbose_name='',
        orderable=False
    )
    tags = columns.TagColumn(url_name='plugins:netbox_rack_concept:conceptcomponent_list')

    class Meta(NetBoxTable.Meta):
        model = ConceptComponent
        fields = (
            'pk', 'id', 'name', 'label', 'device', 'concept', 'component_type', 'port_type', 'positions', 'color',
            'connection', 'connect', 'description', 'tags', 'created', 'last_updated',
        )
        default_columns = ('name', 'device', 'component_type', 'port_type', 'connection', 'connect')


#
# Component tabs of a planned device. Columns, icons, row colors and buttons follow the
# tables on dcim's device component tabs (DeviceInterfaceTable, DeviceFrontPortTable, ...).
#

PORT_TYPE_CHOICES = {
    ConceptComponentTypeChoices.TYPE_INTERFACE: InterfaceTypeChoices,
    ConceptComponentTypeChoices.TYPE_FRONT_PORT: PortTypeChoices,
    ConceptComponentTypeChoices.TYPE_REAR_PORT: PortTypeChoices,
    ConceptComponentTypeChoices.TYPE_CONSOLE_PORT: ConsolePortTypeChoices,
    ConceptComponentTypeChoices.TYPE_CONSOLE_SERVER_PORT: ConsolePortTypeChoices,
    ConceptComponentTypeChoices.TYPE_POWER_PORT: PowerPortTypeChoices,
    ConceptComponentTypeChoices.TYPE_POWER_OUTLET: PowerOutletTypeChoices,
}

COMPONENT_ICONS = {
    ConceptComponentTypeChoices.TYPE_CONSOLE_PORT: 'console',
    ConceptComponentTypeChoices.TYPE_CONSOLE_SERVER_PORT: 'console-network-outline',
    ConceptComponentTypeChoices.TYPE_POWER_PORT: 'power-plug-outline',
    ConceptComponentTypeChoices.TYPE_POWER_OUTLET: 'power-socket',
}

PATCH_CONNECT_TYPES = (
    (ConceptComponentTypeChoices.TYPE_INTERFACE, _('Interface')),
    (ConceptComponentTypeChoices.TYPE_CONSOLE_SERVER_PORT, _('Console Server Port')),
    (ConceptComponentTypeChoices.TYPE_CONSOLE_PORT, _('Console Port')),
    (ConceptComponentTypeChoices.TYPE_FRONT_PORT, _('Front Port')),
    (ConceptComponentTypeChoices.TYPE_REAR_PORT, _('Rear Port')),
)

# What each component type can be connected to
CONNECT_TYPES = {
    ConceptComponentTypeChoices.TYPE_INTERFACE: (
        (ConceptComponentTypeChoices.TYPE_INTERFACE, _('Interface')),
        (ConceptComponentTypeChoices.TYPE_FRONT_PORT, _('Front Port')),
        (ConceptComponentTypeChoices.TYPE_REAR_PORT, _('Rear Port')),
    ),
    ConceptComponentTypeChoices.TYPE_FRONT_PORT: PATCH_CONNECT_TYPES,
    ConceptComponentTypeChoices.TYPE_REAR_PORT: PATCH_CONNECT_TYPES,
    ConceptComponentTypeChoices.TYPE_CONSOLE_PORT: (
        (ConceptComponentTypeChoices.TYPE_CONSOLE_SERVER_PORT, _('Console Server Port')),
        (ConceptComponentTypeChoices.TYPE_FRONT_PORT, _('Front Port')),
        (ConceptComponentTypeChoices.TYPE_REAR_PORT, _('Rear Port')),
    ),
    ConceptComponentTypeChoices.TYPE_CONSOLE_SERVER_PORT: (
        (ConceptComponentTypeChoices.TYPE_CONSOLE_PORT, _('Console Port')),
        (ConceptComponentTypeChoices.TYPE_FRONT_PORT, _('Front Port')),
        (ConceptComponentTypeChoices.TYPE_REAR_PORT, _('Rear Port')),
    ),
    ConceptComponentTypeChoices.TYPE_POWER_PORT: (
        (ConceptComponentTypeChoices.TYPE_POWER_OUTLET, _('Power Outlet')),
    ),
    ConceptComponentTypeChoices.TYPE_POWER_OUTLET: (
        (ConceptComponentTypeChoices.TYPE_POWER_PORT, _('Power Port')),
    ),
}


def _is_interface_of(record, port_types):
    return record.component_type == ConceptComponentTypeChoices.TYPE_INTERFACE and record.port_type in port_types


def _cable_status(record, table):
    cable = table.paths.get_cable(record)
    return cable.status if cable else ''


def _render_component(component):
    if component is None:
        return placeholder('')
    return format_html(
        '{} <i class="mdi mdi-chevron-right"></i> {}', linkify(component.device), linkify(component)
    )


class ComponentActionsColumn(columns.ActionsColumn):
    """Hands the button template the record's cable without a query per row."""

    def render(self, record, table, **kwargs):
        record.table_cable = table.paths.get_cable(record)
        record.table_connect_types = (
            () if _is_interface_of(record, NONCONNECTABLE_IFACE_TYPES) else CONNECT_TYPES[record.component_type]
        )
        return super().render(record, table, **kwargs)


class ConceptDeviceComponentTable(NetBoxTable):
    """
    Base for the component tabs. The view has to set `paths` (a ConceptPaths instance)
    before the table is rendered.
    """
    paths = None

    name = tables.Column(verbose_name=_('Name'), attrs={'td': {'class': 'text-nowrap'}})
    port_type = tables.Column(verbose_name=_('Type'))
    color = columns.ColorColumn(verbose_name=_('Color'))
    # These read from `paths`; the pk accessor merely avoids a query on the model property.
    cable = tables.Column(accessor='pk', orderable=False, verbose_name=_('Cable'))
    cable_color = tables.Column(accessor='pk', orderable=False, verbose_name=_('Cable Color'))
    link_peer = tables.Column(accessor='pk', orderable=False, verbose_name=_('Link Peers'))
    tags = columns.TagColumn(url_name='plugins:netbox_rack_concept:conceptcomponent_list')
    actions = ComponentActionsColumn(
        extra_buttons="{% include 'netbox_rack_concept/inc/component_buttons.html' %}"
    )

    class Meta(NetBoxTable.Meta):
        model = ConceptComponent
        row_attrs = {
            'data-name': lambda record: record.name,
            'data-virtual': lambda record: 'true' if _is_interface_of(record, VIRTUAL_IFACE_TYPES) else 'false',
            'data-cable-status': _cable_status,
        }

    def render_name(self, record, value):
        if record.is_pass_through:
            icon = 'square-rounded' if self.paths.get_cable(record) else 'square-rounded-outline'
        elif _is_interface_of(record, (InterfaceTypeChoices.TYPE_LAG,)):
            icon = 'reorder-horizontal'
        elif _is_interface_of(record, VIRTUAL_IFACE_TYPES):
            icon = 'circle'
        elif _is_interface_of(record, WIRELESS_IFACE_TYPES):
            icon = 'wifi'
        else:
            icon = COMPONENT_ICONS.get(record.component_type, 'ethernet')
        return format_html('<i class="mdi mdi-{}"></i> {}', icon, linkify(record))

    def render_port_type(self, record, value):
        # Free text on the model, but normally one of NetBox's own type slugs.
        choices = dict(unpack_grouped_choices(PORT_TYPE_CHOICES[record.component_type]))
        return choices.get(value, value)

    def render_cable(self, record):
        return placeholder(linkify(self.paths.get_cable(record)))

    def render_cable_color(self, record):
        cable = self.paths.get_cable(record)
        if cable is None or not cable.color:
            return placeholder('')
        return format_html('<span class="color-label" style="background-color: #{}">&nbsp;</span>', cable.color)

    def render_link_peer(self, record):
        return _render_component(self.paths.get_peer(record))


class ConceptDeviceEndpointTable(ConceptDeviceComponentTable):
    """Interfaces, console ports, console server ports, power ports and power outlets."""
    connection = tables.Column(accessor='pk', orderable=False, verbose_name=_('Connection'))

    class Meta(ConceptDeviceComponentTable.Meta):
        fields = (
            'pk', 'id', 'name', 'label', 'port_type', 'color', 'description', 'cable', 'cable_color', 'link_peer',
            'connection', 'tags', 'created', 'last_updated', 'actions',
        )
        default_columns = ('pk', 'name', 'label', 'port_type', 'description', 'cable', 'link_peer', 'connection')

    def render_connection(self, record):
        return _render_component(self.paths.trace(record)[1])


class ConceptDevicePortTable(ConceptDeviceComponentTable):
    """Front and rear ports."""
    mappings = tables.Column(accessor='pk', orderable=False, verbose_name=_('Mappings'))

    class Meta(ConceptDeviceComponentTable.Meta):
        fields = (
            'pk', 'id', 'name', 'label', 'port_type', 'color', 'positions', 'mappings', 'description', 'cable',
            'cable_color', 'link_peer', 'tags', 'created', 'last_updated', 'actions',
        )
        default_columns = (
            'pk', 'name', 'label', 'port_type', 'color', 'positions', 'mappings', 'description', 'cable', 'link_peer',
        )

    def render_mappings(self, record):
        mappings = self.paths.get_mappings(record)
        return placeholder(format_html_join(', ', '{}:{}', ((port, pos) for _own, port, pos in mappings)))


class ConceptCableTable(NetBoxTable):
    id = tables.Column(linkify=True, verbose_name=_('ID'))
    label = tables.Column(linkify=True)
    concept = tables.Column(accessor='termination_a__device__concept', linkify=True, verbose_name=_('Concept'))
    status = columns.ChoiceFieldColumn()
    type = columns.ChoiceFieldColumn()
    color = columns.ColorColumn()
    termination_a_device = tables.Column(
        accessor='termination_a__device', linkify=True, verbose_name=_('Device A')
    )
    termination_a = tables.Column(linkify=True, verbose_name=_('Component A'))
    termination_b_device = tables.Column(
        accessor='termination_b__device', linkify=True, verbose_name=_('Device B')
    )
    termination_b = tables.Column(linkify=True, verbose_name=_('Component B'))
    tags = columns.TagColumn(url_name='plugins:netbox_rack_concept:conceptcable_list')

    class Meta(NetBoxTable.Meta):
        model = ConceptCable
        fields = (
            'pk', 'id', 'label', 'concept', 'status', 'type', 'color', 'termination_a_device', 'termination_a',
            'termination_b_device', 'termination_b', 'description', 'tags', 'created', 'last_updated',
        )
        default_columns = (
            'id', 'concept', 'status', 'type', 'termination_a_device', 'termination_a', 'termination_b_device',
            'termination_b',
        )
