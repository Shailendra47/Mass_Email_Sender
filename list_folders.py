
import imaplib
import getpass

EMAIL = "harshit@profilent.digital"
SERVER = "imap.hostinger.com"

password = getpass.getpass("Enter your Hostinger mailbox password: ")

try:
    mail = imaplib.IMAP4_SSL(SERVER, 993)
    mail.login(EMAIL, password)

    status, response = mail.select('"INBOX.Sent"')

    if status == "OK":
        print("\nSUCCESS: Python can open your Sent folder.")
        print("Folder: INBOX.Sent")
        print("Messages in folder:", response[0].decode())
    else:
        print("\nCould not open Sent folder.")
        print(response)

    mail.logout()

except Exception as error:
    print("\nConnection failed:")
    print(error)

input("\nPress Enter to close...")
