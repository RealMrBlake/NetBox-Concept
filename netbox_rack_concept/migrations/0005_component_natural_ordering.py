from django.db import migrations, models


class Migration(migrations.Migration):
    """Sort components naturally (1, 2, 10), using the same collation as dcim."""

    dependencies = [
        ('dcim', '0197_natural_sort_collation'),
        ('netbox_rack_concept', '0004_component_unique_per_type'),
    ]

    operations = [
        migrations.AlterField(
            model_name='conceptcomponent',
            name='name',
            field=models.CharField(db_collation='natural_sort', max_length=64),
        ),
    ]
