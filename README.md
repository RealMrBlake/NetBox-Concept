# netbox-rack-concept

Rack blueprints for NetBox 4.6 and 4.7. A rack concept is a fully planned rack including
its equipment, but it is **not** a real rack and contains **no** real devices. Concepts
therefore don't appear in the rack or device lists, don't distort utilization reports, and
don't use up serial numbers or IP addresses.

Once the plan is final, you can turn the concept into real NetBox objects, once or twenty
times over.

## Features

| Task | Where |
|---|---|
| Real rack → concept | **Copy to concept** on the rack page. You can choose a different width, height and starting unit; devices that no longer fit are left out and reported as warnings. |
| Concept → concept (variant) | **Clone concept** on the concept page |
| Two concepts → one larger concept | **Merge** in the menu, or **Merge with another** on the concept page. Stacks, for example, two half-height racks into a full one. The upper concept is shifted up by the height of the lower one; both sources stay unchanged. |
| Two real racks → one new concept | Select two racks in the rack list and click **Merge into concept** |
| Concept → real racks (any number) | **Deploy to NetBox**, with a naming pattern such as `DC1-R{n:02d}` |
| Restore the cabling of an existing concept | **Restore cabling** on the concept page |
| Create a concept from scratch | **Rack Concepts → Rack Concepts → +** in the menu |

Also included:

* **Drag-and-drop elevation:** move devices with the mouse, including between the front and
  rear views. Every move is validated on the server; an invalid move is rejected and changes
  nothing.
* **Device images and labels:** the elevation shows the device type's front and rear images
  with the device name on top. In the rear view, a full-depth device only shows its own rear
  image; a shallower device without one (such as a PDU) shows its front image. As with real
  racks, you can switch between images and labels, images only, and labels only. Your browser
  remembers the choice.
* **Partial widths:** 1/1, 1/2, 1/3 and 1/4 with a horizontal slot position, matching the
  partial-width feature of `netbox_utilities`.
* **Tenant and tenant group** on concepts, and a tenant on each planned device.
* **Placeholders without a device type:** reserve space by specifying only a height.
* **Click an empty rack unit** to add a planned device with position and face filled in.
* **Cabling between planned devices:** see [Cabling](#cabling).
* **Export:** front and rear as SVG or PNG (PNG also with both sides in one image), or the
  whole concept as a draw.io diagram. PNGs are drawn in the browser, so the server needs no
  image library.
* REST API, filters, CSV import/export, bulk editing, changelog, journal, tags, custom fields
  and global search, as for core NetBox objects.

## Cabling

NetBox's own `dcim.Cable` can only connect real components, so the plugin has its own models:

* **ConceptComponent:** an interface, front/rear port, power port/outlet or console
  (server) port on a planned device. Planned devices have the same component tabs as real
  ones.
* **ConceptCable:** connects two components. Both must belong to devices in the same concept,
  and each component can only have one cable. Use **Connect** on any free component.

**Sync components** on a planned device creates the components defined by its device type,
including the front/rear port mapping of patch panels. You can run it again at any time:
existing components and their cables are kept. Placeholders without a device type have
nothing to sync; add their components by hand.

### Copying cables from real racks

Copying a real rack, or merging two real racks, into a concept also copies the ports of the
real devices and the cables between them, including status, type, color and label.

These cables are not copied; the number skipped is shown as a warning:

* Cables to anything outside the concept, such as an uplink switch in another rack. This
  includes devices without a rack position, such as vertically mounted 0U PDUs, because they
  are not copied themselves.
* Cables with more than one termination per side, such as MPO trunks.

Cloning or merging **concepts** does not copy their cables. Use **Restore cabling** on the new
concept to add the cables that exist between the real devices; cables that were only planned
have to be added by hand.

### Restoring the cabling of existing concepts

Before version 0.2.5, copying a rack could lose cables or attach them to the wrong port. To
fix an existing concept, open it and click **Restore cabling**. This:

* adds missing ports and cables as they currently exist on the real devices the concept was
  copied from,
* moves cables that an earlier version attached to the wrong port of the same name, and
* leaves all other planned cables unchanged.

Copied cables that you have since deleted from the concept are created again if both of their
ports are free. Concept devices that are not linked to a real device are ignored.

## Working with other plugins

**netbox-reorder-rack** works on real devices, which a concept doesn't have, so this plugin
brings its own drag-and-drop elevation. Once deployed, a concept is an ordinary rack and
netbox-reorder-rack works as usual.

> `netbox-reorder-rack` **v1.1.5 requires NetBox 4.7**. On NetBox 4.6, pin an earlier version
> (`netbox-reorder-rack<1.1.5`).

**netbox_utilities** provides partial widths for real devices. This plugin reads them when
copying a rack and writes them when deploying a concept. The field names of `netbox_utilities`
are not publicly documented, so they can be changed in `PLUGINS_CONFIG` (see
[Configuration](#configuration)). If `netbox_utilities` is missing or the mapping doesn't
match, partial widths are not written and a warning is logged; everything else still works.

## Installation

### From Git

```bash
source /opt/netbox/venv/bin/activate
pip install git+https://git.mrblake.cc/MrBlake/NetBox-Concept.git
```

Append `@<ref>` to install a specific version, branch or commit:

```bash
pip install git+https://git.mrblake.cc/MrBlake/NetBox-Concept.git@v0.1.0
```

To keep the plugin installed when `upgrade.sh` runs, also add it to
`/opt/netbox/local_requirements.txt`:

```
git+https://git.mrblake.cc/MrBlake/NetBox-Concept.git
```

### From a local checkout

```bash
source /opt/netbox/venv/bin/activate
pip install /path/to/netbox-rack-concept
```

### Enabling the plugin

In `configuration.py`:

```python
PLUGINS = [
    'netbox_rack_concept',
    # optional, in any order:
    'netbox_utilities',
    'netbox_reorder_rack',
]
```

Then run:

```bash
cd /opt/netbox/netbox
python manage.py migrate
python manage.py collectstatic --no-input
sudo systemctl restart netbox netbox-rq
```

## Updating

```bash
source /opt/netbox/venv/bin/activate
pip install --upgrade --force-reinstall --no-deps git+https://git.mrblake.cc/MrBlake/NetBox-Concept.git
cd /opt/netbox/netbox
python manage.py migrate
python manage.py collectstatic --no-input
sudo systemctl restart netbox netbox-rq
```

`--force-reinstall --no-deps` is needed because pip otherwise assumes that a Git URL with an
unchanged version has nothing new to install. If you use `local_requirements.txt` and
`upgrade.sh`, updates are installed whenever the referenced branch or tag changes.

> The migrations are written by hand. If `0001_initial.py` can't be applied on a new
> installation because base fields differ in your NetBox, delete it and run
> `python manage.py makemigrations netbox_rack_concept`.

## Configuration

All settings are optional. The defaults are:

```python
PLUGINS_CONFIG = {
    'netbox_rack_concept': {
        # Defaults for new concepts
        'default_u_height': 42,
        'default_width': 19,

        # Show the "Copy to concept" button on the rack page
        'enable_rack_tab': True,

        # Status of the objects created by a deployment
        'deployed_rack_status': 'planned',
        'deployed_device_status': 'planned',

        # Mapping to the partial widths of netbox_utilities.
        # Leave 'model' empty if netbox_utilities adds the fields directly to dcim.Device.
        'partial_width': {
            'enabled': True,
            'model': 'netbox_utilities.RackDevicePosition',
            'device_field': 'device',
            'fraction_field': 'width_fraction',
            'position_field': 'horizontal_position',
        },
    }
}
```

## REST API

Base path: `/api/plugins/rack-concepts/`

| Method | Endpoint | Purpose |
|---|---|---|
| `GET/POST` | `concepts/` | List and create concepts |
| `GET/PATCH/DELETE` | `concepts/{id}/` | A single concept |
| `POST` | `concepts/copy-from-rack/` | Copy a real rack into a concept (optional: `override_width`, `override_u_height`, `override_starting_unit`) |
| `POST` | `concepts/{id}/clone/` | Duplicate a concept |
| `POST` | `concepts/{id}/restore-cabling/` | Add and correct cables based on the real devices; returns the number `copied`, `corrected` and `skipped` |
| `POST` | `concepts/merge/` | Stack two concepts into a larger one (`concept_bottom`, `concept_top`) |
| `POST` | `concepts/{id}/deploy/` | Deploy a concept (supports `dry_run`) |
| `GET` | `concepts/{id}/elevation/` | Calculated elevation as JSON |
| `GET/POST` | `devices/` | Planned devices |
| `GET/POST` | `components/` | Components of planned devices |
| `GET/POST` | `cables/` | Concept cables |

Example: ten racks from one concept, as a dry run first:

```bash
curl -s -X POST https://netbox.example/api/plugins/rack-concepts/concepts/3/deploy/ \
  -H "Authorization: Token $NETBOX_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
        "name_pattern": "DC1-R{n:02d}",
        "count": 10,
        "start_index": 1,
        "site": 4,
        "location": 12,
        "create_devices": true,
        "device_name_pattern": "{rack}-{name}",
        "dry_run": true
      }'
```

Response:

```json
{
  "dry_run": true,
  "racks": ["DC1-R01", "…", "DC1-R10"],
  "devices_per_rack": 7,
  "total_devices": 70,
  "warnings": ["Blank panel 3 has no role. NetBox requires one, so it will not be created."]
}
```

Set `dry_run` to `false` to create the objects. A deployment runs in **one** transaction: if
any rack or device fails, nothing is created.

## What is not deployed

A concept describes rack space, not operational data. Deploying it does **not** create cables,
interfaces beyond the device type's templates, IP addresses or asset tags. Planned devices
without a role, device type or position are skipped; the confirmation page lists them before
you deploy.

## Languages

The plugin is available in English and German and follows the language set in the NetBox user
preferences. The translation is in `netbox_rack_concept/locale/de/LC_MESSAGES/`.

## Permissions

The usual NetBox object permissions apply: `view`, `add`, `change` and `delete` for
`rackconcept`, `conceptdevice`, `conceptcomponent` and `conceptcable`. In addition:

* Deploying a concept requires `dcim.add_rack`.
* **Restore cabling** requires `add_conceptcomponent`, `add_conceptcable` and
  `change_conceptcable`. The REST API endpoint also requires `add_rackconcept`.

## License

MIT
