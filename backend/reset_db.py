#!/usr/bin/env python3
"""Reset database by dropping all tables and recreating them."""
from models.database import Base, engine

if __name__ == "__main__":
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    print("Database reset successfully!")