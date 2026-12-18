"""Local/SSH administration; passwords are prompted, never passed as arguments."""
from __future__ import annotations
import argparse
import getpass
import json
from pathlib import Path

from .application import Application
from .auth import ROLES, Auth, password_hash
from .config import load_env_file
from .database import Database


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    user = sub.add_parser("create-user")
    user.add_argument("--email", required=True)
    sso = sub.add_parser("authorize-sso", help="Autoriza el ingreso con Avanzar Services para un correo")
    sso.add_argument("--email", required=True)
    off = sub.add_parser("deactivate-user", help="Retira el acceso y cierra las sesiones de un usuario")
    off.add_argument("--email", required=True)
    role = sub.add_parser("set-role", help="Asigna el rol administrador o usuario a una cuenta existente")
    role.add_argument("--email", required=True)
    role.add_argument("--role", required=True, choices=ROLES)
    sub.add_parser("hash-password")
    sub.add_parser("recover")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    load_env_file(root / ".env", override=True)
    if args.command in {"authorize-sso", "deactivate-user", "set-role"}:
        db = Database.from_env()
        db.initialize()
        if args.command == "set-role":
            Auth(db).set_role(args.email, args.role)
            print(f"Rol asignado: {args.role}")
        elif args.command == "authorize-sso":
            created = Auth(db).authorize_sso_user(args.email)
            print("Acceso autorizado" if created else "La cuenta ya existia; queda activa")
        else:
            Auth(db).deactivate_user(args.email)
            print("Acceso retirado")
    elif args.command in {"hash-password", "create-user"}:
        password = getpass.getpass("Contraseña (minimo 12 caracteres): ")
        if password != getpass.getpass("Repetir contraseña: "):
            raise SystemExit("Las contraseñas no coinciden")
        if args.command == "hash-password":
            print(password_hash(password))
        else:
            db = Database.from_env()
            db.initialize()
            Auth(db).create_user(args.email, password)
            print("Cuenta creada")
    else:
        app = Application(root, background=False)
        result = app.ledger.query()
        print(json.dumps({"summary": result["summary"], "total": result["total"], "import_issues": result["import_issues"]}))


if __name__ == "__main__":
    main()
