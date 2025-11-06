#!/usr/bin/env python3
import sys
from wb_kiz_bot.db import init_db, create_invite

def main():
    init_db()
    comment = sys.argv[1] if len(sys.argv) > 1 else ""
    code = create_invite(comment)
    print(code)

if __name__ == "__main__":
    main()
