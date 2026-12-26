# Nexus | Unified workspace assistant

![Dashboard with a task summary](workspace.png)

Nexus groups deadlines and priorities from multiple tools in one view. This is a three-person ITC6250 project by Ghipbumm Choi, Sumukh Sachin Pitre and Yifei Huang. My role covered AI and backend work. I built the JavaScript [attention panel](frontend/js/attention-panel.js) with AI assistance.

The panel displays overdue, upcoming and high-priority tasks. The team separated the display logic from data retrieval and sorting.

## Run locally

Use a Python virtual environment. From the repository root, install the packages in requirements.txt and requirements-dev.txt, then run `python -m pytest`. See the [development guide](Development.md) for local API configuration, frontend startup and demo commands. Keep real credentials out of Git.

## Architecture

The HTML and JavaScript interface talks to FastAPI. Service modules coordinate requests through repositories and database adapters. Gmail, Calendar, Notion and Slack use prepared fixtures in this snapshot. A task appears in one attention group, even when several conditions apply.

[Version 10 technical notes](docs/Version10_Documentation.md)

[Explore my portfolio](https://yifei0127.github.io/#nexus) · Yifei Huang · Northeastern University
