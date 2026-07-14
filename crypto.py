import os
import hashlib
import logging
from io import BytesIO

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.backends import default_backend

from config import FILE_SIGNATURE, FILE_SIGNATURES

logger = logging.getLogger(__name__)


def generate_key(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac(
        'sha256',
        password.encode('utf-8'),
        salt,
        100000,
        32
    )


def detect_file_extension(data: bytes) -> str:
    for sig, ext in FILE_SIGNATURES.items():
        if data.startswith(sig):
            return ext
    return 'bin'


def stream_encrypt(file_stream: BytesIO, password: str, original_ext: str) -> BytesIO:
    salt = os.urandom(16)
    iv = os.urandom(16)
    key = generate_key(password, salt)
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv), backend=default_backend()).encryptor()
    padder = padding.PKCS7(128).padder()

    output = BytesIO()
    output.write(FILE_SIGNATURE + salt + iv + original_ext[:32].ljust(32, '\0').encode('utf-8'))

    try:
        file_stream.seek(0)
        file_data = file_stream.read()

        padded_data = padder.update(file_data) + padder.finalize()
        encrypted_data = cipher.update(padded_data) + cipher.finalize()
        output.write(encrypted_data)

        output.seek(0)
    except Exception as e:
        logger.error(f"Encryption error: {str(e)}", exc_info=True)
        raise

    return output


def stream_decrypt(file_stream: BytesIO, password: str) -> tuple:
    try:
        header = file_stream.read(72)
        if len(header) < 72 or not header.startswith(FILE_SIGNATURE):
            raise ValueError("Invalid file format or file is corrupted")

        salt = header[8:24]
        iv = header[24:40]
        file_ext = header[40:72].decode('utf-8', errors='ignore').split('\x00', 1)[0]

        key = generate_key(password, salt)
        cipher = Cipher(algorithms.AES(key), modes.CBC(iv), backend=default_backend()).decryptor()
        unpadder = padding.PKCS7(128).unpadder()

        file_stream.seek(72)
        encrypted_data = file_stream.read()

        decrypted_data = cipher.update(encrypted_data) + cipher.finalize()

        try:
            unpadded_data = unpadder.update(decrypted_data) + unpadder.finalize()
        except ValueError as e:
            raise ValueError("Wrong password or file is corrupted") from e

        output = BytesIO(unpadded_data)
        output.seek(0)

        detected_ext = detect_file_extension(unpadded_data[:16])
        final_ext = detected_ext if detected_ext != 'bin' else file_ext

        return output, final_ext
    except Exception as e:
        logger.error(f"Decryption error: {str(e)}", exc_info=True)
        raise
