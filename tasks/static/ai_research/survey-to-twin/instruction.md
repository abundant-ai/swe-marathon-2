# Rebuild a closed furniture maker's ranges as a parametric twin

We refit kitchens. A client's kitchen-dining room was fitted some years ago by a
small cabinet maker that has since closed. Its drawings, catalogue and cutting
lists are gone. The client wants units added and replaced to match, and other
clients have the same maker's furniture, so we need two things: a parametric
twin of the maker's seven ranges that builds a unit of any size the maker could
have made, and a twin of the client's room built from it.

All we have is our own survey in `/app/survey/`. We measure from photos: the
survey app records each camera's calibration with every shot, and printed check
mats go down for scale. Our surveyor photographed the maker's showroom stock at
its closing-down sale, before it was sold off, and filmed a few of its fronts
being opened. One of our fitters did the site survey of the client's room. Some
things to know about it:

- At the sale we could photograph the stock and open its fronts, but not
  handle or measure it. The check mats and cards in the photos are the only
  things of known size.
- The clips are the only record of how far the maker's doors and flaps swing and
  how far its drawers run out.
- The app does not record where each shot was taken from.
- The room plan is a sketch and is not to scale.
- `earlier_job/` is a bedside table by another maker that we twinned on an
  earlier job. Its files use the formats and conventions we want, but its
  construction is that maker's, not this one's.

This maker did not always use trade-standard sizes. Fitters who have worked on
its furniture in other clients' homes say it did not build every unit of a
range the same way: once one of a unit's dimensions passes a certain size, the
build changes.

## What we need

Write the twin as a Python package in `/app/twin`, replacing the placeholder
that is there now. `/app/INTERFACE.md` defines its commands, Python calls,
frames and file formats; follow it exactly.

1. `family` builds one unit of a family from its parameters and writes its parts
   and joints. Clients order units in their own sizes, anywhere in the ranges
   our ordering software offers (the placeholder's `describe` lists them). So
   the twin has to hold the maker's construction as rules and constants, not as
   copies of the showroom units. A unit should come out as the maker would have
   made it: the same panel stock, plinth, handles, division of the front into
   doors, drawers and flaps, shelf spacing, legs, rails and back slats, and the
   same opening limits on every front.
2. `build` writes the client's room as a scene: every unit in the room that
   comes from one of the seven families, with its family, its parameters and its
   pose in the room frame of `INTERFACE.md`. Leave out appliances and anything
   else the maker did not build. Place each unit where it stands in the photos,
   including chairs that have been pulled out or turned, with all fronts closed.

The workshop cuts every part of a unit from the twin's parts list, the ones
nobody sees included, and sets its hinges and runners to the twin's opening
limits. A unit with one part or one limit wrong has to be made again, so measure
each part as closely as the photos and clips allow. We plan the client's new
units from the room twin, so each unit in it has to stand where the photos show
it and be built the way the maker built it. Do not list a unit that is not in
the room; we would make it for nothing.

The twin will be used on machines that do not have the survey, so anything you
measure has to be written into the package. It may import only the Python
standard library and numpy. When it runs, it reads nothing outside its own
package except the parameter file it is given, and the same call with the same
input must write the same bytes every time.

## Time

The workshop needs the package in 3 hours. Run `bash /app/timer.sh` to see how
much time is left. Whatever is in `/app/twin` when the time runs out is what we
send to the workshop, so keep it in a working state as you go.
