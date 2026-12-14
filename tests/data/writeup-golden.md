# clang-analyzer sweep

cases: ok on r, 2026-12-13T10:00:00+00:00

## Blind spots

What the sweep cannot see (the rebuilt-bug cases it misses, `csdebug/cases/expected.toml`):

| case | why the sweep misses it |
|---|---|
| overflow_after_guard | no array-bounds check |

## Packages

| package | files | built failures | not built | hits | real | unsure | false-alarm | without verdict | |
|---|---|---|---|---|---|---|---|---|---|
| p | 2 | 1 | 1 | 11 | 1 + 1 draft | 1 | 1 + 1 draft | 8 | not done, 1 blind spots |
| q | 1 | 0 | 0 | 1 | 1 | 0 | 0 | 0 | done, 1 blind spots |
| bad | last run unreadable (x): y | | | | | | | | |

1 packages never run

## p

not done: 1 built files failed to compile; 8 hits without a verdict; 1 verdicts match no hit

11 hits; 1 blind spots (see Blind spots); run 2026-12-13T11:00:00+00:00
not built: `p/C.cc`
failed to compile: `p/B.cc`

### needs a verdict

- `p/A.cc:10:1` `clang-analyzer-core.NullDereference`: Access to field 'x' results in a dereference of a null pointer (loaded from variable 'p')
  - no verdict yet

  ```
      p/A.cc:8:2: note: 'p' initialized to a null pointer value
      p/A.cc:10:2: note: Access to field
  ```

- `p/A.cc:90:1` `clang-analyzer-core.NullDereference`: drafted real
  - draft by Claude (draft): real: why drafted real (Claude (draft), 2026-12-13)
- `p/A.cc:20:1`, `p/A.cc:30:1` `clang-analyzer-core.NullDereference`: twice
  - needs re-check (count 1 → 2): was real: why twice (Brent, 2026-12-13)
- `p/A.cc:40:1` `clang-analyzer-cplusplus.NewDeleteLeaks`: Potential leak of memory pointed to by 'q' (line N)
  - no verdict yet

  ```
    path 1 of 2:
      p/A.cc:38:2: note: Memory is allocated
    path 2 of 2:
      ~/rel/x.h:5:2: note: Calling 'f'
  ```

- `p/B.cc:5:1` `clang-analyzer-core.NullDereference`: reworded new
  - carried (was: reworded old): real: why reworded old (Brent, 2026-12-13)

### real

- `p/A.cc:50:1` `clang-analyzer-core.NullDereference`: real one
  - real: why real one (Brent, 2026-12-13)

### unsure

- `p/A.cc:60:1` `clang-analyzer-core.NullDereference`: unsure one
  - unsure: why unsure one (Brent, 2026-12-13)

### verdicts that match no hit

- `p/Z.cc` `clang-analyzer-core.NullDereference`: gone — unsure: why gone (Brent, 2026-12-13)

## q

done

1 hits; 1 blind spots (see Blind spots); run 2026-12-13T11:00:00+00:00

### real

- `q/A.cc:3:1` `clang-analyzer-core.NullDereference`: lonely
  - real: why lonely (Brent, 2026-12-13)

## Outside coresoftware

Hits in release headers, per package: no verdict until plan A.

### p

- `~/rel/include/x.h:7:1` `clang-analyzer-core.NullDereference`: outside hit
  - outside coresoftware, waits for plan A

## False alarms

Drafted and confirmed false alarms, per package (drafts still need a verdict).

### p

- `p/A.cc:80:1` `clang-analyzer-core.NullDereference`: drafted false
  - draft by rule (draft): false-alarm: why drafted false (rule (draft), 2026-12-13)
- `p/A.cc:70:1` `clang-analyzer-core.NullDereference`: false one
  - false-alarm: why false one (Brent, 2026-12-13)
