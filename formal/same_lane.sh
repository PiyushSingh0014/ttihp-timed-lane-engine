#!/usr/bin/env bash
# Prove that the lane in src/ behaves exactly like the lane of an older commit.
#
#   bash formal/same_lane.sh [commit]        (default: baa7a44, the lane before the speed rewrite)
#
# Both lanes are cut open at their registers. ABC then proves that every output and every
# register's next value is the same function of the registers and inputs. This is a full proof, but
# only for a rewrite that keeps the registers and their names. The reset values are not compared.
# Needs yosys and yosys-abc. Takes about 10 seconds.
set -euo pipefail
cd "$(dirname "$0")/.."
OLD=${1:-baa7a44}
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir "$T/old"
for f in tle_lane.v tle_neural.v tle_repair.v tle_isa.vh tle_lane_fields.vh; do git show "$OLD:src/$f" > "$T/old/$f"; done

read_lane() {   # <source folder> <name> <stash>
  echo "read_verilog -sv -DTLE_FLOP_IMEM -I$1 $1/tle_lane.v $1/tle_neural.v $1/tle_repair.v"
  echo "prep -flatten -top tle_lane; memory_map; opt_clean; rename tle_lane $2; design -stash $3"
}
{
  read_lane "$T/old" old a
  read_lane "$PWD/src" new b
  cat <<Y
design -copy-from a -as old old; design -copy-from b -as new new
delete -port old/w:rst_n new/w:rst_n
cd old; connect -set rst_n 1'b1; cd new; connect -set rst_n 1'b1; cd ..
opt -full; opt_dff -keepdc; dffunmap; opt_clean
expose -evert-dff -dff -shared old new
techmap; opt_clean
select -assert-none t:*DFF* t:*dff*
write_blif $T/both.blif
Y
} > "$T/run.ys"
yosys -q -l "$T/yosys.log" "$T/run.ys" > /dev/null 2>&1 || { tail -5 "$T/yosys.log"; exit 1; }
for k in old new; do awk -v m=$k '/^\.model/{p=($2==m)} p' "$T/both.blif" > "$T/$k.blif"; done
echo "$(grep -c '^\.latch\|^\.names' "$T/new.blif") nodes, $(awk '/^\.outputs/{f=1} /^\.names/{f=0} f' "$T/new.blif" | tr ' ' '\n' | grep -vc '^\\\?$\|^.outputs') outputs and register inputs compared with $OLD"
yosys-abc -c "cec $T/old.blif $T/new.blif" > "$T/abc.log" 2>&1
if grep -q "Networks are equivalent" "$T/abc.log"; then echo "PASS: the two lanes are the same"; else grep -i "equiv\|verification\|output" "$T/abc.log" | head; echo FAIL; exit 1; fi
