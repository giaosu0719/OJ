import django.db.models.deletion
from django.db import migrations, models


def create_remote_language(apps, schema_editor):
    Language = apps.get_model('judge', 'Language')
    Language.objects.get_or_create(key='REMOTE', defaults={
        'name': 'Remote',
        'short_name': 'Remote',
        'common_name': 'Remote',
        'ace': 'text',
        'pygments': 'text',
        'template': '',
        'info': '',
        'description': 'Submitted on a remote judge.',
        'extension': 'txt',
        'include_in_problem': False,
        'file_only': False,
    })


class Migration(migrations.Migration):

    dependencies = [
        ('judge', '0242_merge_0236_judge_storages_0241_merge_20260827_1125'),
    ]

    operations = [
        migrations.AddField(
            model_name='problem',
            name='remote_code',
            field=models.CharField(blank=True, default='', help_text='Codeforces: 1234A or 100001B (gym). AtCoder: abc300/abc300_a. VNOJ: post.', max_length=64, verbose_name='remote problem code'),
        ),
        migrations.AddField(
            model_name='problem',
            name='remote_judge',
            field=models.CharField(blank=True, choices=[('codeforces', 'Codeforces'), ('atcoder', 'AtCoder'), ('vnoj', 'VNOJ')], default='', help_text='If set, users submit on this site instead of our judges.', max_length=20, verbose_name='remote judge'),
        ),
        migrations.CreateModel(
            name='RemoteAccount',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('judge', models.CharField(choices=[('codeforces', 'Codeforces'), ('atcoder', 'AtCoder'), ('vnoj', 'VNOJ')], max_length=20, verbose_name='remote judge')),
                ('handle', models.CharField(max_length=100, verbose_name='handle')),
                ('verified_at', models.DateTimeField(blank=True, null=True, verbose_name='verified at')),
                ('verify_started_at', models.DateTimeField(blank=True, null=True, verbose_name='verification started at')),
                ('verify_code', models.CharField(blank=True, max_length=64, verbose_name='verification problem')),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='remote_accounts', to='judge.profile', verbose_name='user')),
            ],
            options={
                'verbose_name': 'remote account',
                'verbose_name_plural': 'remote accounts',
                'unique_together': {('user', 'judge')},
            },
        ),
        migrations.CreateModel(
            name='RemoteSubmission',
            fields=[
                ('submission', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, primary_key=True, related_name='remote', serialize=False, to='judge.submission', verbose_name='submission')),
                ('judge', models.CharField(choices=[('codeforces', 'Codeforces'), ('atcoder', 'AtCoder'), ('vnoj', 'VNOJ')], max_length=20, verbose_name='remote judge')),
                ('handle', models.CharField(max_length=100, verbose_name='handle')),
                ('remote_code', models.CharField(max_length=64, verbose_name='remote problem code')),
                ('state', models.CharField(choices=[('SEARCHING', 'Searching'), ('QUEUED', 'Queued'), ('JUDGING', 'Judging'), ('DONE', 'Done'), ('STALE', 'Stale')], db_index=True, default='SEARCHING', max_length=10, verbose_name='state')),
                ('window_start', models.DateTimeField(verbose_name='window start')),
                ('window_end', models.DateTimeField(verbose_name='window end')),
                ('remote_id', models.CharField(blank=True, max_length=32, null=True, verbose_name='remote submission id')),
                ('remote_url', models.CharField(blank=True, max_length=255, verbose_name='remote submission URL')),
                ('remote_language', models.CharField(blank=True, max_length=100, verbose_name='remote language')),
                ('stale_reason', models.CharField(blank=True, choices=[('fetch_failed', 'Remote site could not be reached'), ('queue_timeout', 'Waited too long in the remote queue'), ('judging_timeout', 'Remote judging took too long'), ('not_listed', 'Remote submission disappeared from the listing')], max_length=20, verbose_name='stale reason')),
                ('attempt', models.PositiveIntegerField(default=0, verbose_name='attempt')),
                ('next_check_at', models.DateTimeField(blank=True, db_index=True, null=True, verbose_name='next check at')),
                ('deadline', models.DateTimeField(blank=True, null=True, verbose_name='deadline')),
            ],
            options={
                'verbose_name': 'remote submission',
                'verbose_name_plural': 'remote submissions',
                'unique_together': {('judge', 'remote_id')},
            },
        ),
        migrations.RunPython(create_remote_language, migrations.RunPython.noop, atomic=True),
    ]
