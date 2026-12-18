/* Nexus V9: Needs attention controller.

Connects the bell button to the panel built by attention-panel.js (rendering) and api.js (data).

*/

(function () {

    'use strict';



    const wrapper = document.querySelector('.attention');

    const bellButton = document.getElementById('attention-button');

    const badge = document.getElementById('attention-count');

    const panel = document.getElementById('attention-panel');

    const root = document.getElementById('attention-root');

    const closeButton = document.getElementById('attention-close');



    // Shows the number of tasks on the badge, and in the button's

    // accessible neame for screen readers.

    function updateBadge(total) {

        badge.textContent = total;

        badge.hidden = total === 0;



        const label = total ===1

            ? '1 task needs attention'

            : `${total} tasks need attention`;

        bellButton.setAttribute('aria-label', label);

    }

    

    // Wraps api.js so the badge updates whenever the panel loads data.

    const attentionApi = {

        async getAttentionItems() {

            const result = await NexusAttention.getAttentionItems();

            updateBadge(result.ok ? result.total : 0);

            return result;

        }

    };



    // attention-panel.js builds the panel's contents inside #attention-root

    // and loads the data straight away.

    const attentionPanel = NexusAttentionPanel.mount(root, { api: attentionApi });



    function openPanel() {

        panel.hidden = false;

        bellButton.setAttribute('aria-expanded', 'true');



        // Move keyboard focus into the panel, onto its Refresh button.

        const refreshButton = root.querySelector('.nx-attention__refresh');

        if (refreshButton) refreshButton.focus();

    }

    

    function closePanel(returnFocus) {

        panel.hidden = true;

        bellButton.setAttribute('aria-expanded', 'false');



        // Return focus to the bell, so keyboard users aren't lost.

        if (returnFocus) bellButton.focus();

    }



    // Bell button: open the panel if it's closed, close it if it's open.

    bellButton.addEventListener('click', () => {

        if (panel.hidden) {

            openPanel();

        } else {

            closePanel(true);

        }

    });



    // Close button

    closeButton.addEventListener('click', () => closePanel(true));



    // Escape closes the panel, but only while it's open.

    document.addEventListener('keydown', (event) => {

        if (event.key === 'Escape' && !panel.hidden) {

            closePanel(true);

        }

    });



    // Clicking anywhere outside the bell and panel closes it

    document.addEventListener('click', (event) => {

        if(!panel.hidden && !wrapper.contains(event.target)) {

            closePanel(false);

        }

    });



    // Lets other scripts update the panel after tasks change, for example:

    // NexusAttentionUI.refresh();

    window.NexusAttentionUI = {

        refresh: () => attentionPanel.refresh()

    };



})();