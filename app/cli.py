import click

from .auth import hash_password, validate_account
from .models import User, db


def register(app):
    @app.cli.command("create-admin")
    @click.argument("email")
    @click.option("--name", default="Administrator")
    @click.password_option()
    def create_admin(email, name, password):
        """Create an administrator, or promote an existing account."""
        email = email.strip().lower()
        error = validate_account(name, email, password)
        if error:
            raise click.ClickException(error)
        user = db.session.scalar(db.select(User).filter_by(email=email))
        if user is None:
            user = User(email=email, name=name)
            db.session.add(user)
        user.password_hash = hash_password(password)
        user.role = "admin"
        user.is_active = True
        db.session.commit()
        click.echo(f"{email} is now an administrator.")
