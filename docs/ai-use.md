# How AI was used

The competition allows AI tools and asks entrants to describe how they used them. This project used
them for nearly all of the engineering work, and this page says so plainly.

**Tool.** Claude, by Anthropic, working through Claude Code. The models were Claude Opus 5.5 and Claude Opus 5.6. Commits are
made under PiyushSingh0014's name, and every commit written with Claude carries a `Co-Authored-By` line that names the model.

## Who did what

| Work | Claude | PiyushSingh0014 |
|---|---|---|
| Goal and direction | Read the competition page, compared approaches and proposed the architecture and a plan | Set the goal, approved the plan |
| Design decisions | Prepared the options with measurements and a recommendation | Decided: no processor on the chip, three lanes instead of four, settings-only timing fix, final timing accepted |
| Instruction set, golden model, assembler, RTL | Wrote them | |
| Protocol programs and host library | Wrote them | |
| Tests, formal properties, coverage | Wrote them and fixed the failures | Ran the full test and formal suites on their own PC from 15 December on |
| Chip builds | Configured the flow, read the logs and fixed the failures. Started the builds up to 7 December | Started or approved the builds after that, through scripts or by merging |
| Pull requests | Wrote them | Merged them |
| Documents, including this one | Wrote the drafts | |

## How the work was checked

Text and code from a language model can be wrong and still look right, so nothing was accepted because it looked right.

- **An executable specification.** The RTL has to match the golden model on every pad and every clock, under
  directed and random programs.
- **References that share no code with the design.** Device models and decoders were written from protocol specifications without
  using the model. They were written by the same AI, so a misreading of a specification could be in both places. Checks
  against published values, such as CRC tables and check values, reduce this risk but do not remove it.
- **Proofs.** The FIFOs, bit stuffing, CRC and pad safety are proved by a solver for all inputs.
- **Planted bugs.** Nine deliberate errors were put into the RTL to show that the proofs notice real mistakes.
- **Independent tools.** Place and route, design-rule checks, LVS and gate-level simulation come from the Tiny Tapeout flow.

[`verification.md`](verification.md) has the results and lists what has not been checked. Nothing has run on hardware yet.

## Mistakes the AI made

Some examples, because they show what the checks are for:

- The first host port lost received data when a read ended early. A pin-level test found it.
- The bit stuffer mishandles stuffing that is turned on in the middle of a long run. A formal proof found it, and it is now a documented rule.
- To fix the timing, Claude set a build option that the installed tool version declares but never uses. The next build's log
  showed it had no effect, and it was removed.
- An earlier area report named the wrong critical path. Reading the full timing report corrected it.
- An earlier area report said slew and capacitance were signed off in every corner. They are only reported, and the final
  build has warnings, which are now listed in [`area.md`](area.md#slew-and-capacitance-warnings).

## The blind protocol exercise

Three protocols were implemented after the instruction set was frozen, to test whether the chip
is general ([`blind.md`](blind.md)). "Blind" means that the design did not take them into account. It does not mean that they were unknown to the AI: they
are public protocols, and a language model has probably seen descriptions of them in training.
