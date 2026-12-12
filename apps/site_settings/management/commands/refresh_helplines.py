import json

from django.core.management.base import BaseCommand

from common.helplines import SNAPSHOT, fetch_from_site, refresh_helplines


class Command(BaseCommand):
    help = (
        "Read the site's crisis lines now (as the 6-hourly task does). With "
        "--snapshot, also rewrite common/helplines.json, the copy emails use "
        "when Redis has none."
    )

    def add_arguments(self, parser):
        parser.add_argument('--snapshot', action='store_true', help='Rewrite common/helplines.json too.')

    def handle(self, *args, **options):
        if options['snapshot']:
            data = fetch_from_site()
            SNAPSHOT.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            self.stdout.write(f"Wrote {SNAPSHOT.name}: {len(data['countries'])} countries, checked {data['checked']}.")
        refresh_helplines()
        self.stdout.write('Crisis lines refreshed.')
