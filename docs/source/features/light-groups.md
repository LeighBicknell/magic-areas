# 💡 Light Groups

The **Light Groups** feature organizes the lights in an area and switches them on and off for you, based on who is in the room and what the room is doing.

For each area, Magic Areas creates a Home Assistant [light group](https://www.home-assistant.io/integrations/light.group/) with all the `light` entities assigned to it. You can also sort lights into **categories** and say, for each category, when it should be on.

!!! warning
    No group is created if there are no `light` entities in the area.

!!! note "Upgrading from an earlier version?"
    Your settings are converted automatically and your lights keep behaving as before. See [Upgrading to light rules](#upgrading-to-light-rules) for what changed.

## 🌈 Light categories

You can put lights into four categories:

- **Overhead lights**: main ceiling lights for general lighting.
- **Accent lights**: decorative lighting, such as under-cabinet strips or wall sconces.
- **Task lights**: lights for a desk, a workspace or reading.
- **Sleep lights**: dim lights for night time or bedtime.

Each category that has lights gets its own `light` group in Home Assistant. You can use that group on dashboards and in automations.

A light can be in more than one category. If any of its categories says it should be on, it is on.

!!! note "Sleep lights and Sleep: two different things"
    **Sleep lights** and **Accent lights** (with the word "lights") are *categories*, meaning lists of lights.
    **Sleep** and **Accent** on their own are *area states*, meaning what the room is doing right now. They come from the Sleep entity and the Accent entity you set for the area (see [Area States](../concepts/area-states.md)).
    A room can be in the Sleep state with no Sleep lights, and the other way round.

!!! warning
    Magic Areas only controls lights while the `Light Control` switch of the area is on. See [The Light Control switch](#the-light-control-switch).

## 🧭 Situations

Each category has one dropdown for each **situation**. A situation is a combination of the area's Sleep and Accent states. Only one situation applies at any moment, so there is nothing to combine and no priority setting.

| Situation | When it applies | Shown when |
|-----------|-----------------|------------|
| **Normally** | Sleep is off and Accent is off. | Always. |
| **While Sleep is on** | Sleep is on and Accent is off. | The area has a Sleep entity. |
| **While Accent is on** | Accent is on and Sleep is off. | The area has an Accent entity. |
| **While Sleep and Accent are both on** | Sleep and Accent are both on. | The area has both a Sleep entity and an Accent entity. |

If an area has no Sleep entity, Sleep counts as off. If it has no Accent entity, Accent counts as off. Dropdowns that don't apply to the area are hidden, but Magic Areas keeps the values you chose. If you add the entity later, the dropdown comes back with your values still in it.

**A hint at the top of the form.** When the area lacks a Sleep entity, an Accent entity or both, the Light Groups form shows one line of help at the top (once, not for each category). It tells you which entity to set, and where. Which line you see depends on what the area is missing:

| The area has | The line at the top of the form |
|--------------|---------------------------------|
| Neither a Sleep entity nor an Accent entity | "To also choose what these lights do while Sleep or Accent is on, set a Sleep entity or an Accent entity in Advanced area state tracking." |
| A Sleep entity, but no Accent entity | "To also choose what these lights do while Accent is on, set an Accent entity in Advanced area state tracking." |
| An Accent entity, but no Sleep entity | "To also choose what these lights do while Sleep is on, set a Sleep entity in Advanced area state tracking." |
| Both a Sleep entity and an Accent entity | No line. |

For the current situation, a category is switched by **only** its dropdown for that situation. The other three dropdowns of the category are ignored.

## 🎛️ The four choices

Each dropdown has four choices:

| Choice | The category is… |
|--------|------------------|
| **Off** | Off, always. |
| **On while occupied** | On while the room is occupied (including once it has been occupied for a while). Off when the room is clear. |
| **On once occupied for N min** | Off when someone arrives. On once the room has been occupied for N minutes. Off when the room is clear. N is the area's **Extended state time required** setting (5 minutes by default), and the dropdown shows the actual number. |
| **On, even when the room is clear** | On all the time, whether the room is occupied or not. |

**Example.** A bedroom has a Sleep entity, and Overhead lights are set like this:

- Normally: **On while occupied**
- While Sleep is on: **Off**

During the day, the overhead lights come on when you enter and go off when you leave. Once the Sleep state turns on, the overhead lights go off and stay off, even though the room is occupied. When Sleep turns off again, they come back on if someone is still there.

## 🌙 Only on when it's dark

Each category has a checkbox, **Only on when it's dark**. When it is ticked, the lights of that category are switched off whenever it is bright, whatever the dropdown says. When it is dark, the dropdown decides as usual.

- It only works if the area has a **Dark entity** (the area's light sensor). Without one, the checkbox is hidden and has no effect.
- New categories start with this ticked.

**Example.** Task lights are set to **On while occupied** with **Only on when it's dark** ticked. You walk in at noon and the room is bright, so they stay off. At dusk the room becomes dark while you are in it, and they switch on. In the morning, when it gets bright again, they switch off (unless you also tick the next box).

## 🚪 Only switch when someone arrives or the room becomes clear

The second checkbox is **Only switch when someone arrives or the room becomes clear**. Use it for lights that should decide once and then be left alone.

When it is ticked, the category makes its decision at two moments only:

1. when someone **arrives** (the room goes from clear to occupied), and
2. when the room **becomes clear**.

While the room stays occupied, the category is not switched again. Changes to Sleep, Accent, darkness and "occupied for N min" are ignored until the room becomes clear. That includes the lights going off when it turns bright.

**Example.** Overhead lights are set to **On while occupied** with **Only on when it's dark** and this box ticked. You arrive in the evening when it is dark, so they come on. The sun doesn't matter now: if the room becomes bright while you are in it, the lights stay on. When you leave, the room becomes clear, the category decides again, and the lights go off.

If you arrive when it is bright, the category decides "off" at that moment and keeps that decision. If it then gets dark while you are in the room, the lights do **not** come on. They will come on the next time someone arrives in the dark.

While the room is clear, this box has no effect. The category follows its dropdown normally.

If Home Assistant restarts while someone is in the room, Magic Areas remembers the last decision, so the lights keep it.

## 🧩 Lights in several categories, and lights in no category

**Lights in several categories.** Magic Areas works out one answer for each light, using every category the light is in. If at least one category says on, the light is on. It is off only when every category it is in says off. There is no race between categories, and a light always gets one command.

**Example.** `light.desk` is in Task lights and Accent lights. Task lights say off, and Accent lights say on. The light is on.

**Lights in no category.** Lights in the area that are in no category are not switched on by Magic Areas. At the bottom of the form there is a checkbox, **Turn off lights that aren't in any category when the room becomes clear**. When it is ticked (the default), those lights are switched off when the room becomes clear. When it is not ticked, Magic Areas leaves them alone.

The help text under the checkbox lists the lights concerned. It starts with "These lights aren't in any category (as of when this form was opened):" followed by one line per light, or says "Every light in this area is in a category (as of when this form was opened)." when there are none. It reflects the saved settings at the moment you opened the form, so it does not change while you edit.

If one of those lights is itself a group of lights, its line says so, for example: "Office All Lights is a group of Desk lamp, Ceiling, Shelf. Turning it off also turns those lights off. To stop Magic Areas switching it, add it to Exclude entities in Basic area options." See the next section.

Lights in no category never count as manual, because Magic Areas doesn't track them.

### Light groups from other integrations

Some integrations create a light that is a group of the other lights in an area. The Linus Dashboard, for example, creates an "All Lights" light for each area, such as `light.linus_dashboard_all_lights_area_office`. Magic Areas sees it as a light that is in no category.

When the room becomes clear and the checkbox above is ticked, Magic Areas turns that group off, and the group turns off all its member lights. This includes lights set to "On, even when the room is clear" and lights that are manual. Magic Areas treats the group as a separate light, so the rule that a light stays on if any of its categories wants it on does not apply to the members.

**Example.** The office has a desk lamp set to "On, even when the room is clear", and the Linus Dashboard group `Office All Lights` contains the desk lamp and the ceiling light. When the office becomes clear, Magic Areas turns off `Office All Lights`, and the desk lamp goes off with it.

The form lists such a group in the help text with its member lights, so you can see it. To stop Magic Areas switching it, add the group to **Exclude entities** in **Basic area options**. That removes it from the area for Magic Areas only. It does not change the group or the other integration.


## ✋ Manual control, light by light

Magic Areas will not fight you. If you change a light yourself, Magic Areas leaves **that light** as you set it until a reset point (see below). Other lights keep working automatically.

### What makes a light manual

A light becomes **manual** when it is switched **on or off** by anything other than Magic Areas itself. That includes:

- the wall switch or the light's own app,
- a dashboard card or the Home Assistant app,
- a voice assistant,
- a script or an automation,
- a Magic Areas category group or the area's **All lights** group, used from a dashboard, from voice or from an automation.

!!! note "Switching a whole group makes all its lights manual"
    If you turn a category group (or the **All lights** group) on or off from a dashboard or by voice, every light in that group becomes manual. The groups only show information. They don't send commands of their own, so a group switched by hand counts as a manual change for each of its lights.

What does **not** make a light manual:

- Changing only **brightness or colour** while the light stays on. (Adaptive Lighting can change these as much as it likes.)
- A light going `unavailable` or `unknown` and coming back.
- Changes made while the `Light Control` switch is off (see below).
- Changes made while Home Assistant is not running. Magic Areas can't see these.
- Changes made by Magic Areas itself.

Changes you make while the room is **clear** do count. If you switch a light on in an empty room, Magic Areas leaves it on.

While a light is manual, Magic Areas sends it no commands. Its entry in `reasons` says when and how it became manual.

### Reset points

There is no timer. A light stays manual until one of these happens:

| Moment | What happens |
|--------|--------------|
| The room **becomes clear** | All manual lights of the area become automatic again. |
| The room is **clear** and **Sleep** turns on or off | All manual lights become automatic. |
| The room is **clear** and **Accent** turns on or off | All manual lights become automatic. |
| The room is **clear** and it becomes **dark** or **bright** | All manual lights become automatic. |
| The `Light Control` switch is turned **off and on** again | All manual lights become automatic. |
| You turn off a category's **Manual** switch (see below) | The lights of that category become automatic. |

While the room is **occupied**, changes to Sleep, Accent and darkness do **not** reset manual lights. If you turn on a light in the evening and then Sleep starts, your light stays as you left it.

After every reset, Magic Areas applies the rules straight away, so the lights move to what the rules say.

### Manual switches

If you turn on the feature **Create manual override switches** for the area, Magic Areas creates a switch for each category that has lights, called "<Category> Manual", for example "Task Lights Manual".

- The switch is **on** when at least one light of the category is manual.
- Turning it **on** makes all lights of the category manual, including unavailable ones.
- Turning it **off** makes all lights of the category automatic again, including lights that are also in other categories. The rules are applied straight away.
- The switch has an attribute `manual_lights` that lists the manual lights of the category.

A light that is manual and in two categories shows both switches as on. There are no per-light switches and no switch for the whole room.

**Record ignored changes** is a separate setting and works as before.

### The Light Control switch

The `Light Control` switch of the area turns all of this on or off for an area.

- **Off:** Magic Areas sends no commands and records no manual changes. Manual lights it knew about are remembered, but ignored. Every light's reason says "Light control is off".
- **On again:** all manual lights become automatic and the rules are applied straight away.

## 🔍 Why is this light on? The `reasons` attribute

Each category group has an attribute `reasons` with one plain-English sentence per light. The sentence starts with **On** or **Off**, and always matches what Magic Areas wants for that light. You can see it under *Attributes* on the group's entity page.

Examples:

```yaml
reasons:
  light.desk: "On: Task lights (Normally: on while occupied)"
  light.ceiling: "Off: no category turns it on (Overhead lights: Off while Sleep is on)"
  light.window: "Off: Overhead lights only on when it's dark"
  light.hallway: "On: Kept since the room became occupied (Overhead lights: only switch when someone arrives or the room becomes clear)"
  light.lamp: "Manual since 21:14 (switched off by hand)"
  light.shelf: "Manual since 15 Dec 21:14 (set to manual)"
```

How to read them:

- `On: …` names each category that turns the light on, and the situation and choice that did it. When there are several, they are separated by `;`.
- `Off: no category turns it on (…)` names each category the light is in and why it says off.
- `Off: … only on when it's dark` means the dark box is ticked and the room is bright.
- `Kept since the room became occupied (…)` or `…became clear (…)` means the category is using its "arrive or clear" decision and not looking at the room right now.
- `Manual since 21:14 (…)` means the light is manual. The time is local time on a 24-hour clock. The date is added when it isn't today. The part in brackets says whether the light was switched on by hand, switched off by hand, or set to manual (for example with the Manual switch).
- `Light control is off` means the `Light Control` switch is off.

No extra entities are created for reasons.

## 📋 The other attributes

Each category group also has these attributes:

| Attribute | Meaning | Example |
|-----------|---------|---------|
| `lights` | The lights in the category. | `["light.desk", "light.lamp"]` |
| `controlling` | `true` when none of the group's lights is manual. `false` when at least one is. It works like the old `controlling` attribute, so existing automations keep working. | `true` |
| `manual_lights` | The lights that are manual, with the time and how they became manual (`on`, `off` or `marked`). | `{"light.lamp": {"since": "2026-12-15T21:14:03+00:00", "how": "off"}}` |
| `reasons` | See above. | |
| `held_result` | Only on categories with "Only switch when someone arrives or the room becomes clear": the last decision (`on`) and the moment it was made (`arrived` or `cleared`). | `{"on": true, "trigger": "arrived"}` |

The **All lights** group shows `controlling` as `true` when at least one of its category groups is controlling.

## 🔄 After a restart

- Home Assistant saves `manual_lights` and `held_result` and gives them back after a restart. This works whether or not the manual override switches feature is on.
- Magic Areas does **not** switch any light just because Home Assistant started. It reacts to real changes after that.
- Lights changed by hand while Home Assistant was off are not noticed.
- If a category group is restored with `controlling: false` from an older version, all of its lights are treated as manual.
- When you change the light groups settings and the area reloads, lights that are no longer in a category are dropped from that group's `manual_lights` and `reasons`.

## 🚀 Examples

### 🛋️ Movie night with accent lights

- Accent entity: a media player (on while playing).
- Accent lights: **While Accent is on: On while occupied**. **Normally: Off**.
- Overhead lights: **While Accent is on: Off**. **Normally: On while occupied**.

When the film starts, the overhead lights go off and the accent lights come on. When it ends, they swap back.

### 💤 Bedroom at night

- Sleep entity: a "bedtime" switch.
- Overhead lights: **Normally: On while occupied**. **While Sleep is on: Off**.
- Sleep lights: **While Sleep is on: On while occupied**. **Normally: Off**.

When bedtime starts, the overhead lights go off and the dim lights come on. If you step out for a drink and come back, the dim lights follow the room: off when it's clear, on when you return.

### 🚿 Bathroom lights that decide once

- Overhead lights: **Normally: On while occupied**, **Only on when it's dark** ticked, **Only switch when someone arrives or the room becomes clear** ticked.

The lights come on if it is dark when you walk in. They stay on if the room becomes bright, and go off when you leave.

## 🎚️ Brightness and color temperature

Magic Areas **does not control brightness or color temperature**. It only switches lights on and off. Use an integration such as:

- [Adaptive Lighting](https://github.com/basnijholt/adaptive-lighting/)
- [Circadian Lighting](https://github.com/claytonjn/hass-circadian_lighting)

They work with Magic Areas, and their brightness and color changes don't make lights manual.

## ⬆️ Upgrading to light rules

This section lists what changed when light groups moved to situations and choices.

### What happens when you upgrade

Your old light settings are converted for you the first time the new version starts, so your lights keep behaving as they did. You don't have to do anything. Open **Configure light groups** to see your settings in the new form.

The old settings are replaced in the form by:

- one dropdown per situation for each category,
- the two checkboxes, **Only on when it's dark** and **Only switch when someone arrives or the room becomes clear**,
- the setting for lights in no category.

The old labels "Nobody there", "Just arrived", "Been there a while", "act on", and the setting that decided whether Sleep or Accent wins, are gone. Meta areas are not changed.

### How old settings are converted

For each category with lights, Magic Areas looks at the old list of states (the states in which the group should be on) and the old "act on" setting.

**Step 1: the dropdowns.** Only the old states `occupied`, `extended`, `sleep` and `accented` count.

| If the old list… | …this dropdown becomes |
|------------------|------------------------|
| contains `occupied` | Normally: On while occupied |
| has no `occupied` but contains `extended` | Normally: On once occupied for N min |
| has neither | Normally: Off |
| contains `sleep` | While Sleep is on: On while occupied |
| does not contain `sleep` | While Sleep is on: Off |
| contains `accented` | While Accent is on: On while occupied |
| does not contain `accented` | While Accent is on: Off |
| contains `sleep` or `accented` | While Sleep and Accent are both on: On while occupied |
| contains neither `sleep` nor `accented` | While Sleep and Accent are both on: Off |
| is empty | All four dropdowns: Off |

**Step 2: the "act on" setting.**

| If the old "act on" setting was… | …the result is |
|----------------------------------|----------------|
| Occupancy and state (the default) | Arrive-or-clear box not ticked. |
| Occupancy only | Arrive-or-clear box **ticked**. |
| State only | Arrive-or-clear box not ticked, and a notice is created in **Repairs** (see below). |
| Neither | All four dropdowns Off. |

**Step 3: the rest.**

| Setting | Converted to |
|---------|--------------|
| Only on when it's dark | Ticked for every category, because the old behaviour always switched lights off when the room was bright (if the area had a Dark entity). |
| Turn off lights that aren't in any category when the room becomes clear | Ticked. |
| A category with no lights | The defaults of a new category. |
| Old `sleep` or `accented` for an area that no longer has that entity | Still converted, into the hidden dropdown, so it is there if you set the entity again. |

The minutes in "On once occupied for N min" always come from the area's **Extended state time required** setting, so they follow it if you change it.

**Worked example.** An area has **Extended state time required** set to 5 minutes. A category had the old states `extended` and `sleep` and the default "act on" setting. After the upgrade it has:

- Normally: **On once occupied for 5 min**
- While Sleep is on: **On while occupied**
- While Accent is on: **Off**
- While Sleep and Accent are both on: **On while occupied**
- Only on when it's dark: **ticked**
- Only switch when someone arrives or the room becomes clear: **not ticked**

### "State only" notice in Repairs

The old "act on **state** only" setting meant a category reacted when Sleep or Accent changed but not when someone arrived. The new settings can't do exactly that. Such a category now also switches when someone arrives.

For each category that had this setting, Magic Areas adds a notice in **Settings → Repairs**. It names the area and the category, for example "Bedroom, Sleep lights: setting changed in the upgrade". The notice has no fix button.

- Saving the light groups settings for the area removes the notice.
- You can also press **Ignore** to dismiss it.
- If you want these lights to decide only on arrival and clear, tick **Only switch when someone arrives or the room becomes clear**.

### Your old settings are kept

The upgrade adds the new settings next to the old ones and never changes the old ones. So restoring a backup works. Magic Areas reads the new settings once they exist.

- If you edit light groups in the new form, the **old keys are not updated**. Changes are not carried back.
- Going back to an older version of Magic Areas is **not supported**. If you do it anyway, the older version uses the old settings and ignores the new ones, so your new form edits won't be there.
- If you upgrade again later, the new settings are already there, so nothing is converted again. Any edits made to the old settings in between are not picked up. Re-enter them in the new form.

### What behaves differently

The conversion keeps your lights behaving the same in normal use. These changes still apply:

1. **Lights in several categories are now predictable.** If any category says on, the light is on. Before, each category sent its own command and a shared light could flip between on and off depending on which group acted last.
2. **The arrive-or-clear box now also blocks the bright turn-off.** With the box ticked, a category is not switched again while the room stays occupied, and that includes the turn-off when the room becomes bright. It is only decided again when the room becomes clear.
3. **The Light Control switch records no manual changes while it is off.** Magic Areas ignores everything while the switch is off, and every manual light is cleared when you turn it back on.
4. **A new notice in Repairs for old "state only" categories**, as described above.
5. **Manual control is per light.** Before, one `controlling` flag covered the whole group, so a single change made the whole group manual. Now only the light you changed becomes manual. Switching the whole group makes all its lights manual. `controlling` still works and is `false` when any light is manual.
6. **Category groups and the All lights group no longer send commands.** One component per area decides and sends one command per light that needs to change.
7. **Sleep and Accent no longer have a priority setting.** Exactly one situation applies at any moment.
8. **New attributes:** `reasons`, `manual_lights` and `held_result`.
