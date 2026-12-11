#!/bin/bash
mkdir -p /tmp/tor
cat <<EOF > /tmp/torrc
SocksPort 9050
DataDirectory /tmp/tor
MaxCircuitDirtiness 1
NewCircuitPeriod 1
EOF
tor -f /tmp/torrc &
sleep 5
proxychains4 -q python3 bot.py
