# Build version identity

A build identity connects a kernel, its modules and the image that loads them. This
reference describes the inputs and validation used by the version-aware build design.
For version selection and local release preparation, see [Choosing versions and
preparing releases](../development/platform-versioning.md).

One identity record supplies the kernel name, module directory and image metadata. This
avoids independent labels that appear compatible but refer to different source or
configuration inputs.

## Inputs

| Input | Source |
| --- | --- |
| Upstream Linux version and archive SHA-256 | Reviewed source pins in the kernel builder. |
| Platform version | Tracked `VERSION` file, including any beta/RC suffix. |
| Build mode | Development by default; release mode explicitly selected. |
| Development number | Explicit input; `0` for local builds, or a recorded number supplied locally or by a runner. |
| Source revision | Full clean Platform commit; development names include a short form. |
| Model, kernel profile and options | Selected build arguments. |
| Compiler and dependencies | Pinned toolchain, source and dependency-lock inputs. |

Build time and retry attempts are not part of the release identifier. The same identity
and pinned inputs use the same deterministic build environment. Hashes, rather than
matching labels, establish byte-identical output.

Release mode validates the clean source tree, exact `v<platform-version>` tag and
`VERSION` agreement. Qualification and published artifacts are bound to their actual
sources; a dirty working tree cannot be represented by its last commit.

## Kernel and module identity

`CONFIG_LOCALVERSION` comes from the build record; upstream Linux's version fields
remain unchanged. `CONFIG_LOCALVERSION_AUTO` stays disabled. The actual `make
kernelrelease` result must equal the expected value. Invalid characters or names
exceeding Linux's 64-byte release limit fail validation rather than being truncated.

Modules install under `/lib/modules/<exact-kernel-release>/`. Assembly checks that
kernel, modules, rootfs metadata and diagnostic expectations agree, as well as verifying
their complete artifact hashes.

Standard and test kernels have separate release names. When multiple test configurations
use one Platform version, their short configuration discriminators distinguish them. The
manifest retains full configuration hashes, and a discriminator collision fails
validation. Different compiled kernel configurations cannot share a module release.
Changes to a published configuration require a new build/release identity.

Plus and Pro can share a standard kernel/module release when kernel inputs are
identical. Their DTBs and model-specific manifests remain separate; a matching `uname`
value does not make device trees interchangeable.

## Image metadata

The manifest records upstream Linux version, Platform version, build mode, development
number, full source commit, exact kernel release, model, profile/options, compiler,
source/dependency digests and artifact hashes.

Generated `/etc/os-release` exposes `K2_PLATFORM_VERSION` and `BUILD_ID` without
confusing them with Alpine's version. `/etc/k2-unlocked/build.json` holds the complete
build record. These are printer filesystem paths. The main firmware release remains a
separate distribution identity.

## Integration and verification

Version generation replaces fixed suffixes in a coordinated build/runtime change. Kernel
configs, module packaging, rootfs assembly and image metadata consume the same identity.
Init, networking, hardware checks, logging/return and the paired backend retain exact
expected-version checks; a broad `k2unlocked` prefix match would not establish a
compatible candidate.

Regression coverage includes malformed/overlong names, tag/version mismatch, dirty
sources, profile collisions, and mismatched kernel/module/runtime inputs. Matching
rebuilds then pass host tests, artifact audits and local ARM VM checks before the
applicable model-specific hardware qualification.

Previous artifacts remain separate recovery/comparison inputs. Changing their labels,
module directories or manifests cannot qualify them for a new identity.
