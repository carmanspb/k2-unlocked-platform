# K2 kernel compatibility check

Use this reference to understand what the check tells you before trying
K2 Unlocked firmware. The check starts from loaded stock Creality firmware.
For the steps to run it, see the
[printer owner's guide](../user-guide/kernel-compatibility.md).

The check verifies that the selected kernel starts on an eligible printer and
completes the checks included in the release. The installer verifies the
downloaded files. Before writing any payloads, the tool checks the printer and
asks you to acknowledge the risks. A package without a qualified boot workflow
can be inspected without starting a trial.

The tool backs up the inactive firmware space before using it for a one-time
boot. The normal boot selection stays in place. After the original firmware
returns, reporting restores and verifies the inactive contents before
cleaning up backups.

| Result | Meaning |
| --- | --- |
| Passed | The checks completed for this kernel and printer. |
| Failed | The tool recorded a fault or a result that disagreed with the expected boot. |
| Inconclusive | The tool could not gather enough reliable evidence. |

If the printer does not return or the report cannot verify restoration, see
[Recover after the check](../recovery/kernel-test.md).
