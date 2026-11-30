#!/system/bin/sh
# Magisk starts this hook alongside other late-start services.
while [ "$(getprop sys.boot_completed)" != 1 ]; do sleep 2; done
exec /data/adb/lx04-mate/matectl start
