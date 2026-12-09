#!/usr/bin/env python
"""Punto de entrada de Django: python manage.py runserver"""
import os
import sys


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "poliglota_web.settings")
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
