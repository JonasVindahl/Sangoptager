"""Startpunkt — bruges både til udvikling og af PyInstaller."""

import sys

if __name__ == "__main__":
    # Selvtesten afgøres her, før sangoptager.app importeres: er et af
    # appens moduler i stykker i den byggede exe, skal selvtesten stadig nå
    # at skrive sin log i stedet for at PyInstaller viser en fejlboks. Den
    # kører også før enkelt-instans-vagten, logopsætningen og hovedvinduet.
    from sangoptager.selftest import FLAG, main_from_argv

    if FLAG in sys.argv:
        sys.exit(main_from_argv(sys.argv))

    from sangoptager.app import main

    sys.exit(main())
