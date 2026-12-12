import { registerThreadAction } from "@mail/core/common/thread_actions";
import { DiscussChannel } from "@mail/discuss/core/common/discuss_channel_model";
import { fields } from "@mail/model/misc";
import { _t } from "@web/core/l10n/translation";
import { user } from "@web/core/user";
import { patch } from "@web/core/utils/patch";

patch(DiscussChannel.prototype, {
    setup() {
        super.setup(...arguments);
        this.wahy_lesson_room = fields.Attr(false);
    },
});

registerThreadAction("wahy-lesson-room", {
    condition: ({ channel }) => user.isRegularUser && Boolean(channel?.wahy_lesson_room),
    icon: "school",
    name: _t("Lesson and Its Links"),
    async onSelected({ channel, store }) {
        const action = await store.env.services.orm.call("discuss.channel", "action_wahy_open_room", [[channel.id]]);
        await store.env.services.action.doAction(action);
    },
    sequence: 5,
    sequenceGroup: 5,
});
