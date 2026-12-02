"""
Создание аккаунта администратора.
Запуск (один раз, после создания таблицы Users):  python create_admin.py
"""
import getpass

from app import execute, hash_password, query

email = input("Email администратора: ").strip().lower()
password = getpass.getpass("Пароль (не короче 6 символов, при вводе не отображается): ")

if len(password) < 6:
    raise SystemExit("Пароль слишком короткий")
if query("SELECT 1 FROM Users WHERE email = %s", (email,)):
    raise SystemExit("Аккаунт с таким email уже есть")

user_id = query("SELECT COALESCE(MAX(user_id), 0) + 1 AS id FROM Users")[0]["id"]
execute("""INSERT INTO Users (user_id, email, password_hash, role, guest_id)
           VALUES (%s, %s, %s, 'admin', NULL)""",
        (user_id, email, hash_password(password)))
print("Администратор создан. Теперь можно войти на сайте.")
