import os

from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url


database_url = make_url(os.environ["CCRQS_DATABASE_URL"]).set(drivername="postgresql+psycopg")

with create_engine(database_url).connect() as connection:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()
