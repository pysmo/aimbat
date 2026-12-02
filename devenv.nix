{pkgs, ...}: {
  packages = with pkgs; [
    python313
    python315
  ];
  languages.python = {
    enable = true;
    package = pkgs.python314.withPackages (ps:
      with ps; [
        tkinter
        tox
      ]);
    venv.enable = true;
    uv = {
      enable = true;
      sync = {
        enable = true;
        allGroups = true;
      };
    };
  };
  scripts.reset-project.exec = ''
    set -euo pipefail
    export AIMBAT_LOG_LEVEL=DEBUG

    uv run aimbat project delete || true
    uv run aimbat project create

    iccs_events_dir=$(uv run python -c "from testkit.fixtures import ICCS_EVENTS_DIR; print(ICCS_EVENTS_DIR)")
    multi_phase_events_dir=$(uv run python -c "from testkit.fixtures import MULTI_PHASE_EVENTS_DIR; print(MULTI_PHASE_EVENTS_DIR)")

    uv run aimbat data add "$iccs_events_dir"/*/*.BHZ "$multi_phase_events_dir"/*/*.BHZ --no-progress

    # A phase on Z for every phase name picked on each event.
    seismograms=$(uv run aimbat seismogram dump)
    picks=$(uv run aimbat pick dump)
    event_phases=$(uv run python -c "
    import json, sys
    event_of = {s['id']: s['event_id'] for s in json.loads(sys.argv[1])}
    for event_id, name in sorted({(event_of[p['seismogram_id']], p['phase_name']) for p in json.loads(sys.argv[2])}):
        print(event_id, name)
    " "$seismograms" "$picks")
    while read -r event_id phase_name; do
      uv run aimbat phase add "$phase_name" Z --event-id "$event_id"
    done <<< "$event_phases"
  '';
}
