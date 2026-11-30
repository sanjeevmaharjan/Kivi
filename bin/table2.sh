#!/bin/bash

mkdir -p logs/table2/
rm -f logs/table2/*.log

for i in {1..8}; do
    echo "Running kivi for case $i..."
	python kivi_runner.py -c "c$i" 2>&1 | tee logs/table2/c$i.log
    echo "Finished running kivi for case $i."
    echo -e "\n"
done

