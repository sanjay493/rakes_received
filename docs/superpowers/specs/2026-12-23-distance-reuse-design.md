# Reusing the source-to-plant route for rake distances

**Why:** each move of a raw material rake made two new RBS lookups (current to plant, source to current).
RBS's source-to-plant route already lists the km at every station on it, so one lookup can serve the trip.

**Goals**
- Fetch source to plant once, with its stations.
- Rake on that route: km covered, km left and both parts of the map come from it, with no more lookups.
- Rake off that route: look up current to plant and source to current, as before.
- All in one send of the In-Bound report.
- Yards: IISD, BCME (ISP), HSPG, NHSB (RSP), BSCS (BSL), BSPC (BSP), DSEY (DSP), each with its own distances.

**Non-goals:** changing how rakes other than raw material choose their lookups, except that a pair a saved
route to the same yard already answers isn't looked up. Never estimate km covered by subtraction off the route.

**Constraints:** a saved direct lookup always wins over a derived km. A source-to-plant lookup saved without
its stations is looked up once more.

**Approaches**
1. *Use the saved route when the rake is on it, otherwise look up both parts (picked).* Exact, fewest safe lookups.
2. *Always subtract.* Fewer lookups, but on 19 of 54 real trips km covered was 5-118 km too low, and the map
   would have no RBS route for the covered part.
3. *As it was.* Exact, but a new source-to-current pair nearly every time a rake moves.

**Plan**
1. `app.py`: work out km and routes from saved routes; use them for the lists, the share left and the map.
2. `app.py`: ask for source to plant first, and for the other two only once that route is known not to
   hold the current station (or RBS doesn't know the pair).
3. `GET /api/missing_distances`: what the latest list still needs. The extension asks it after its first round
   of lookups, since whether a rake is on the route is only known then, and does one more round.
4. README and extension version.
