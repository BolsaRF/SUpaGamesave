# SaveFinder — Fix UI freeze / "Exception in Tkinter callback" on scan

Root cause: `RecursionError: maximum recursion depth exceeded` inside
CustomTkinter's `_update_dimensions_event` → `_draw` → `find_withtag`,
triggered when many nested rounded `CTkFrame` widgets are added to the
"Detected Save Locations" panel at once after a scan completes.

## Steps
- [x] Read relevant files (gui_app.py, results_view.py, scanner.py, logs)
- [x] Confirm root cause from save_finder.log (RecursionError)
- [x] Get user approval for plan
- [ ] Edit `save_finder/gui_app.py`:
  - [ ] Add re-entrancy guard to `_safe_ctk_update_dimensions_event`
  - [ ] Broaden except to `Exception`
  - [ ] Add `sys.setrecursionlimit()` safety net
- [ ] Verify edits (import / syntax check)
