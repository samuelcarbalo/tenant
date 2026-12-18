from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("messaging", "0001_initial"),
    ]

    operations = [
        migrations.AddConstraint(
            model_name="conversation",
            constraint=models.UniqueConstraint(
                condition=models.Q(("conversation_type", "support"), ("is_active", True)),
                fields=("initiated_by",),
                name="unique_open_support_per_user",
            ),
        ),
    ]
