from sqlmodel import Session, col, select
from aimbat.core import resolve_phase
from aimbat.db import engine
from aimbat.models import AimbatEvent, AimbatSeismogramParameters

with Session(engine) as session:
    events = session.exec(select(AimbatEvent)).all()
    for event in events:
        print(f"{event.time}  {len(event.seismograms)} seismograms")

    # Filter: the selected members of the P phase of the first event
    phase_id = resolve_phase(session, events[0].id, name="P").id
    selected = session.exec(
        select(AimbatSeismogramParameters).where(
            col(AimbatSeismogramParameters.phase_id) == phase_id,
            col(AimbatSeismogramParameters.select),
        )
    ).all()
