from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('judge', '0243_remote_judge'),
    ]

    operations = [
        migrations.AddField(
            model_name='remoteaccount',
            name='rating',
            field=models.IntegerField(blank=True, null=True, verbose_name='rating'),
        ),
        migrations.AddField(
            model_name='remoteaccount',
            name='rating_checked_at',
            field=models.DateTimeField(blank=True, null=True, verbose_name='rating checked at'),
        ),
        migrations.AddField(
            model_name='remoteaccount',
            name='rating_class',
            field=models.CharField(blank=True, max_length=40, verbose_name='rating colour class'),
        ),
    ]
