"""A tiny made-up city, so every test knows exactly what should happen.

Route 501 runs along Queen past Spadina and Bathurst. Route 510 runs along Spadina. The live feed
numbers its stops differently from the schedule, just as the real one does.
"""

import zipfile
from datetime import datetime

import pytest

from bus.clock import TORONTO
from bus.live import City
from bus.places import Places
from bus.schedule import Schedule, load

# A Thursday morning.
NOON = datetime(2026, 12, 31, 12, tzinfo=TORONTO).timestamp()

FILES = {
    "feed_info.txt": """feed_publisher_name,feed_start_date,feed_end_date,feed_version
TTC,20261220,20270102,T1""",
    "calendar.txt": """service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date
week,1,1,1,1,1,0,0,20261220,20270102
party,0,0,0,0,0,0,0,20261220,20270102""",
    "calendar_dates.txt": """service_id,date,exception_type
week,20261225,2
party,20261231,1""",
    "routes.txt": """route_id,route_long_name,route_type,route_color
501,Queen,0,ED1C24
510,Spadina,0,ED1C24
310,Spadina,0,003266
1,Yonge-University Line,1,FFC72C""",
    "stops.txt": """stop_id,stop_name,stop_lat,stop_lon
10,Queen St West at Bathurst St,43.6472,-79.4040
20,Queen St West at Spadina Ave,43.6487,-79.3966
30,Queen St West at University Ave,43.6508,-79.3868
40,Spadina Ave at Queen St West North Side,43.6489,-79.3967
50,Queen St East at Leslie St,43.6632,-79.3306
60,Dundas West Station at Bay 1,43.6567,-79.4529
70,Dundas St West at Spadina Ave,43.6529,-79.3981
99,Broken Stop,43.6,""",
    "trips.txt": """trip_id,route_id,service_id,trip_headsign,shape_id
q1,501,week,East - 501 Queen towards Neville Park,s1
q2,501,week,East - 501 Queen towards Neville Park,s1
late,501,week,East - 501 Queen towards Neville Park,s1
s1,510,week,South - 510 Spadina towards Union Station,s2
fun,510,party,South - 510 Spadina towards Union Station,s2
sat,501,none,East - 501 Queen towards Neville Park,s1""",
    "stop_times.txt": """trip_id,arrival_time,departure_time,stop_id,stop_sequence
q1,12:05:00,12:05:00,10,1
q1,12:10:00,12:10:00,20,2
q1,12:15:00,12:15:00,30,3
q2,12:25:00,12:25:00,10,1
q2,12:30:00,12:30:00,20,2
q2,12:35:00,12:35:00,30,3
late,24:20:00,24:20:00,10,1
late,24:30:00,24:30:00,20,2
late,24:35:00,24:35:00,30,3
s1,12:08:00,12:08:00,70,1
s1,12:12:00,12:12:00,40,2
s1,12:40:00,12:40:00,60,3
fun,12:50:00,12:50:00,40,1
fun,12:55:00,12:55:00,60,2
sat,12:01:00,12:01:00,20,1
sat,12:03:00,12:03:00,30,2""",
    "shapes.txt": """shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence
s1,43.6472,-79.4040,1
s1,43.6508,-79.3868,2
s2,43.6529,-79.3981,1
s2,43.6489,-79.3967,2""",
}


@pytest.fixture(scope="session")
def schedule(tmp_path_factory):
    folder = tmp_path_factory.mktemp("city")
    with zipfile.ZipFile(folder / "city.zip", "w") as z:
        for name, text in FILES.items():
            z.writestr(name, text)
    load(folder / "city.zip", folder / "city.db")
    return Schedule(folder / "city.db")


@pytest.fixture
def city(schedule):
    return City(schedule)


@pytest.fixture(scope="session")
def places(schedule):
    return Places(schedule)
