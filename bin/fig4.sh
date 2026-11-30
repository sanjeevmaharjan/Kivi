#!/bin/bash

mkdir -p logs/fig4/
rm -f logs/fig4/*.log

cases=(6 8)

for i in "${cases[@]}"; do
    echo "Running kivi for case $i..."
	python kivi_runner.py -c "c$i" -s 10 -a -to 1000 2>&1 | tee logs/fig4/c$i.log
    echo "Finished running kivi for case $i."
    echo -e "\n"
done

