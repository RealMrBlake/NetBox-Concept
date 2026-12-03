from django.db import migrations, models


class Migration(migrations.Migration):
    """Allow e.g. front port "1" and rear port "1" on one device, as dcim does."""

    dependencies = [
        ('netbox_rack_concept', '0003_conceptportmapping_bigautofield'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='conceptcomponent',
            name='nbrc_component_unique_device_name',
        ),
        migrations.AddConstraint(
            model_name='conceptcomponent',
            constraint=models.UniqueConstraint(
                fields=('device', 'component_type', 'name'), name='nbrc_component_unique_device_type_name'
            ),
        ),
    ]
