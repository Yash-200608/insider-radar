from alembic import context
from sqlalchemy import create_engine

from radar import db

url = context.config.get_main_option("sqlalchemy.url") or db.database_url()
engine = create_engine(url)
with engine.connect() as connection:
    context.configure(connection=connection, target_metadata=db.metadata)
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()
