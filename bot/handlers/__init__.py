"""
Handlers for the Telegram bot.
"""

from aiogram import Router

from bot.services.lava_binding_schema_compat import (
    install_lava_binding_schema_compat,
)
from bot.services.lava_invoice_compat import install_lava_invoice_compat
from bot.services.lava_payment_safety import install_lava_payment_safety
from bot.services.partner_approval_service import install_partner_referral_approval_guard
from bot.services.prompt_fragment_coalescer import PromptFragmentCoalescingMiddleware
from bot.services.publication_scope_postgres_compat import (
    install_publication_scope_postgres_compat,
)
from bot.services.referral_antifraud_disabled import disable_referral_antifraud

from . import trends_compat as trends_compat_module
from .banana_resolution_pricing_compat import install_banana_resolution_pricing
from .banana_resolution_pricing_compat import router as banana_resolution_pricing_router
from .feed_model_filter_compat import install_feed_model_filter_compat
from .feed_model_filter_compat import router as feed_model_filter_compat_router
from .genjutsu import router as genjutsu_router
from .miniapp_launch_revision_compat import install_miniapp_launch_revision_compat
from .miniapp_lava_payment_methods_compat import install_miniapp_lava_payment_methods
from .miniapp_regression_safety import install_miniapp_regression_safety
from .miniapp_video_continuity_compat import install_miniapp_video_continuity_compat
from .own_profile_feed_compat import install_own_profile_feed_compat
from .pinterest_flow_contract_compat import install_pinterest_flow_contract_compat
from .profile_feed_deeplink_compat import install_profile_feed_deeplink_compat
from .public_offer_compat import install_public_offer_compat
from .public_offer_compat import router as public_offer_compat_router
from .prodamus_payments import install_prodamus_payment_surfaces
from .prodamus_payments import router as prodamus_payments_router

# Publication scope must be installed before generation/common/miniapp import
# their database and keyboard functions. This keeps the established flow while
# adding a separate "profile only" state next to the public discovery feed.
from .publication_scope_compat import (
    install_common_publication_scope_compat,
    install_publication_scope_compat,
)
from .publication_scope_compat import router as publication_scope_compat_router
from .repeat_lookup_compat import install_repeat_lookup_compat
from .repeat_run_confirm_compat import install_repeat_run_confirm_compat
from .repeat_run_confirm_compat import router as repeat_run_confirm_compat_router
from .trend_text_upload import install_text_trend_upload
from .trend_text_upload import router as trend_text_upload_router
from .trend_video_compat import install_trend_video_compat
from .trend_video_compat import router as trend_video_compat_router
from .trends_compat import install_trends_compat
from .trends_compat import router as trends_compat_router

install_publication_scope_postgres_compat()
install_publication_scope_compat()
# Referral blocklists, rate limits and burst auto-bans are intentionally off in
# production. Install the override before admin/common/generation import and
# before any user-facing referral handler can run.
disable_referral_antifraud()
# Install the approval guard before any compatibility installer can import
# bot.miniapp and capture the unguarded referral function.
install_partner_referral_approval_guard()

from . import admin as admin_module
from . import common as common_module
from . import (
    generation as generation_module,
)
from . import (
    lava_checkout as lava_checkout_module,
)
from . import (
    payments as payments_module,
)
from . import repeat_result_compat as repeat_result_compat_module
from .admin_seedance_test_lab import router as admin_seedance_test_lab_router
from .admin_wan3_neironych_lab import router as admin_wan3_neironych_lab_router
from .admin_gemini_image_lab import router as admin_gemini_image_lab_router
from .admin_neironych_nano_lab import router as admin_neironych_nano_lab_router
from .admin_test_lab import router as admin_test_lab_router
from .admin_user_ban import router as admin_user_ban_router
from .batch_generation import router as batch_generation_router
from .freekassa_payments import router as freekassa_payments_router
from .iteropay_checkout import router as iteropay_checkout_router
from .robokassa_payments import install_robokassa_payment_surfaces
from .robokassa_payments import router as robokassa_payments_router
from .image_analyzer import router as legacy_image_analyzer_router
from .notification_campaigns import router as notification_campaigns_router
from .partner_approval import admin_router as partner_approval_admin_router
from .partner_approval import user_router as partner_approval_user_router
from .photo_prompt_vk_result_compat import install_vk_photo_prompt_result_compat
from .prompt_analyzer_v2 import router as prompt_analyzer_v2_router
repeat_result_compat_router = repeat_result_compat_module.router
from .seedance_25_chunk_upload import install_seedance_25_chunk_upload
from .seedance_25_client_compat import install_seedance_25_client_compat
from .seedance_25_fullstack import install_seedance_25_fullstack
from .seedance_25_fullstack import router as seedance_25_fullstack_router
from .seedance_25_new_priority import install_seedance_25_new_priority
from .seedance_25_preview import install_seedance_25_preview
from .seedance_25_preview import router as seedance_25_preview_router
from .seedance_25_public_release import install_seedance_25_public_release
from .seedance_25_telegram_compat import install_seedance_25_telegram_compat
from .seedance_25_telegram_compat import router as seedance_25_telegram_compat_router
from .seedance_25_upload_compat import install_seedance_25_upload_compat
from .seedance_25_video_ref_pricing import install_seedance_25_video_ref_pricing
from .video_generation_compat import router as video_generation_compat_router
from .kling4 import router as kling4_router
from .wan3_prime import router as wan3_prime_router
from .wan3_prime_ops import router as wan3_prime_ops_router
from .seedance_multimodal_compat import (
    install_seedance_multimodal_runtime_compat,
)
from .seedance_multimodal_compat import (
    router as seedance_multimodal_compat_router,
)
from .support import router as support_router
from .trend_route_compat import install_trend_route_compat
from .trend_seedance_25_compat import install_trend_seedance_25_compat

install_repeat_lookup_compat(generation_module, repeat_result_compat_module)
install_repeat_run_confirm_compat(generation_module)
install_pinterest_flow_contract_compat(generation_module)
install_banana_resolution_pricing(admin_module)

# Partner applications and moderation handlers must run before the legacy admin
# router. Existing partners continue to use partner_agreed_at as the financial
# activation flag, while new applications are approved explicitly.
admin_router = Router()
admin_router.include_router(partner_approval_admin_router)
admin_router.include_router(admin_user_ban_router)
admin_router.include_router(banana_resolution_pricing_router)
admin_router.include_router(admin_test_lab_router)
admin_router.include_router(admin_seedance_test_lab_router)
admin_router.include_router(admin_wan3_neironych_lab_router)
admin_router.include_router(admin_gemini_image_lab_router)
admin_router.include_router(admin_neironych_nano_lab_router)
admin_router.include_router(admin_module.router)

# Keep payment safety fixes without changing the established user-facing flow.
install_lava_binding_schema_compat()
install_lava_payment_safety(payments_module)
install_lava_invoice_compat(payments_module, lava_checkout_module)
install_public_offer_compat(payments_module)
legacy_payments_router = payments_module.router
lava_checkout_router = lava_checkout_module.router
legacy_common_router = common_module.router

# Version only Telegram launch URLs with the immutable Docker image revision.
# The configured Mini App base URL stays clean for backend redirects/assets.
install_miniapp_launch_revision_compat(common_module)

# Long Telegram prompts may arrive as several messages because a single text
# message is capped by Telegram. Delay only actual generation prompt handlers
# briefly and coalesce consecutive fragments into one submit. Analyzer routers
# are intentionally excluded because some of their handlers use SkipHandler
# fallback routing after the matched callback returns.
prompt_fragment_coalescer = PromptFragmentCoalescingMiddleware()
generation_module.router.message.middleware(prompt_fragment_coalescer)
batch_generation_router.message.middleware(prompt_fragment_coalescer)

# Ordinary photo-only prompt analysis should use the same compact result structure
# as the VK bot. Voice-only and photo+voice keep the richer Telegram result.
install_vk_photo_prompt_result_compat()

# The unified analyzer owns text, photo, and voice prompt creation. Keep it
# before the legacy analyzer, which still handles video-to-prompt and fallback
# compatibility routes using the same FSM state.
image_analyzer_router = Router()
image_analyzer_router.include_router(prompt_analyzer_v2_router)
image_analyzer_router.include_router(legacy_image_analyzer_router)

# Seedance 2.0 keeps its established multimodal compatibility layer. Seedance
# 2.5 is assembled from isolated compatibility layers so the production branch
# remains untouched: provider/runtime -> chunk uploads -> preview UI -> pricing
# -> public access/billing -> stale-client request compatibility -> Telegram UX
# -> NEW priority. Mini App continuity is installed last so repeat restoration
# feeds the final Seedance/public wrapper as well as every legacy video model.
install_seedance_multimodal_runtime_compat()
install_seedance_25_upload_compat()
install_seedance_25_fullstack()
install_seedance_25_chunk_upload()
install_seedance_25_preview()
install_seedance_25_video_ref_pricing()
install_seedance_25_public_release()
install_seedance_25_client_compat()
install_seedance_25_telegram_compat()
install_seedance_25_new_priority()
install_miniapp_video_continuity_compat()
install_trend_seedance_25_compat()
generation_router = Router()
generation_router.include_router(publication_scope_compat_router)
# Public first-frame photo handling goes before the older Seedance routers so
# it cannot be swallowed by a generic document/photo route.
generation_router.include_router(seedance_25_telegram_compat_router)
generation_router.include_router(seedance_25_fullstack_router)
generation_router.include_router(seedance_25_preview_router)
generation_router.include_router(seedance_multimodal_compat_router)
generation_router.include_router(wan3_prime_ops_router)
generation_router.include_router(kling4_router)
generation_router.include_router(wan3_prime_router)
generation_router.include_router(video_generation_compat_router)
generation_router.include_router(repeat_run_confirm_compat_router)
generation_router.include_router(generation_module.router)

# Provider-specific payment handlers run before the broad legacy payments router,
# while generation and photo analysis keep the original UX routing.
payments_router = Router()
payments_router.include_router(iteropay_checkout_router)
payments_router.include_router(lava_checkout_router)
payments_router.include_router(robokassa_payments_router)
payments_router.include_router(freekassa_payments_router)
payments_router.include_router(prodamus_payments_router)
payments_router.include_router(legacy_payments_router)

# Keep the established common-menu flow. Specific background/support handlers are
# included before the broad legacy common router without replacing its UI.
install_common_publication_scope_compat(common_module)
install_profile_feed_deeplink_compat(common_module)
install_trends_compat(common_module, generation_module, admin_module)
install_text_trend_upload(trends_compat_module)
install_trend_video_compat(trends_compat_module)
install_feed_model_filter_compat(common_module)
install_own_profile_feed_compat()
install_miniapp_regression_safety()
# Route safety must wrap add_post before trend/miniapp routes are registered.
# The trend route itself must be inserted before Mini App's API catch-all.
install_trend_route_compat()
# Mini App checkout keeps legacy `lava`, while explicit UI choices route Card
# and SBP to the exact Lava PAY2ME payment method.
install_miniapp_lava_payment_methods()
install_robokassa_payment_surfaces()
install_prodamus_payment_surfaces()
common_router = Router()
common_router.include_router(partner_approval_user_router)
common_router.include_router(trend_video_compat_router)
common_router.include_router(trend_text_upload_router)
common_router.include_router(trends_compat_router)
common_router.include_router(feed_model_filter_compat_router)
common_router.include_router(genjutsu_router)
common_router.include_router(notification_campaigns_router)
common_router.include_router(repeat_result_compat_router)
common_router.include_router(support_router)
common_router.include_router(public_offer_compat_router)
common_router.include_router(legacy_common_router)

__all__ = [
    "admin_router",
    "admin_seedance_test_lab_router",
    "admin_test_lab_router",
    "banana_resolution_pricing_router",
    "batch_generation_router",
    "common_router",
    "feed_model_filter_compat_router",
    "freekassa_payments_router",
    "generation_router",
    "genjutsu_router",
    "image_analyzer_router",
    "lava_checkout_router",
    "notification_campaigns_router",
    "payments_router",
    "prodamus_payments_router",
    "prompt_analyzer_v2_router",
    "public_offer_compat_router",
    "publication_scope_compat_router",
    "repeat_result_compat_router",
    "repeat_run_confirm_compat_router",
    "robokassa_payments_router",
    "seedance_25_fullstack_router",
    "seedance_25_preview_router",
    "seedance_25_telegram_compat_router",
    "seedance_multimodal_compat_router",
    "support_router",
    "trend_text_upload_router",
    "trend_video_compat_router",
    "trends_compat_router",
]
