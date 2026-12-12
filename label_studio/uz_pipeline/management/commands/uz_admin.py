from django.core.management.base import BaseCommand, CommandError
from users.models import User


class Command(BaseCommand):
    help = 'Foydalanuvchini admin qiladi (is_staff) yoki --remove bilan tekshiruvchiga qaytaradi.'

    def add_arguments(self, parser):
        parser.add_argument('email')
        parser.add_argument('--remove', action='store_true')

    def handle(self, *args, email, remove, **options):
        user = User.objects.filter(email__iexact=email).first()
        if user is None:
            raise CommandError(f'foydalanuvchi yo‘q: {email}')
        user.is_staff = not remove
        user.save(update_fields=['is_staff'])
        self.stdout.write(f'{user.email}: {"tekshiruvchi" if remove else "admin"}')
