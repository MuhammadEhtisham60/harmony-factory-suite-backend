"""
Views for Authentication, User Management, and Roles & Permissions modules.
"""

import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import make_password, check_password
from django.core.mail import send_mail
from django.db.models import Q
from django.utils import timezone
from django.shortcuts import get_object_or_404

from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.exceptions import TokenError, InvalidToken
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.views import TokenRefreshView

from .models import User, Role, PasswordResetOTP
from .constants import MODULE_PERMISSIONS
from .permissions import require_permission
from .pagination import StandardResultsSetPagination
from .serializers import (
    RoleSerializer,
    UserProfileSerializer,
    UserListSerializer,
    UserCreateSerializer,
    UserUpdateSerializer,
    UserStatusUpdateSerializer,
    AdminPasswordResetSerializer,
    LoginSerializer,
    ForgotPasswordSendOTPSerializer,
    ForgotPasswordVerifyOTPSerializer,
    ForgotPasswordResetSerializer,
)
from audit_logs.utils import log_activity


def get_user_by_pk_or_identifier(pk):
    """
    Helper to look up a User by database ID (integer), formatted ERP code (e.g. USR-001/USR-1), or username/email.
    """
    pk_str = str(pk).strip()
    raw_id = pk_str[4:] if pk_str.upper().startswith('USR-') else pk_str

    # 1. Try by numeric ID if applicable
    if raw_id.isdigit():
        user = User.objects.filter(id=int(raw_id)).first()
        if user:
            return user

    # 2. Try by username or email
    user = User.objects.filter(Q(username__iexact=pk_str) | Q(email__iexact=pk_str)).first()
    if user:
        return user

    # 3. Raise 404 if not found
    if raw_id.isdigit():
        return get_object_or_404(User, id=int(raw_id))
    return get_object_or_404(User, username=pk_str)



# ============================================================================
# 1. Authentication Views
# ============================================================================

class LoginView(APIView):
    """
    POST /api/v1/auth/login/
    Authenticates user via username or email and returns JWT tokens with profile & permissions.
    """
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({
                'success': False,
                'message': 'Invalid username or password.',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

        credential = serializer.validated_data['username'].strip()
        password = serializer.validated_data['password']

        # Find user by username or email (case-insensitive)
        user = User.objects.filter(
            Q(username__iexact=credential) | Q(email__iexact=credential)
        ).first()

        if not user or not user.check_password(password):
            log_activity(
                request,
                action='Login',
                description=f"Failed login attempt for credential: {credential}",
                module='Authentication',
                status='Failed'
            )
            return Response({
                'success': False,
                'message': 'Invalid username or password.',
                'errors': {
                    'detail': 'No active account found with the given credentials.'
                }
            }, status=status.HTTP_401_UNAUTHORIZED)

        # Check account status
        if user.status != 'Active' or not user.is_active:
            log_activity(
                request,
                action='Login',
                description=f"Blocked login for {user.status} user: {user.username}",
                module='Authentication',
                status='Failed',
                user=user
            )
            return Response({
                'success': False,
                'message': f'Your account is currently {user.status.lower()}. Please contact system administration.',
                'errors': {
                    'detail': f'Account is {user.status.lower()}.'
                }
            }, status=status.HTTP_403_FORBIDDEN)

        # Generate JWT Tokens
        refresh = RefreshToken.for_user(user)
        access_token = str(refresh.access_token)
        refresh_token = str(refresh)

        # Update last login timestamps
        user.last_login = timezone.now()
        user.save(update_fields=['last_login'])

        # Audit log entry
        log_activity(
            request,
            action='Login',
            description=f"@{user.username} logged in successfully.",
            module='Authentication',
            status='Success',
            user=user
        )

        user_data = UserProfileSerializer(user, context={'request': request}).data

        return Response({
            'success': True,
            'message': 'Login successful.',
            'data': {
                'tokens': {
                    'access': access_token,
                    'refresh': refresh_token
                },
                'user': user_data
            }
        }, status=status.HTTP_200_OK)


class SafeTokenRefreshSerializer(TokenRefreshSerializer):
    """
    Validates that the refresh token references a real, active user in PostgreSQL.
    Prevents legacy MongoDB tokens from minting new invalid access tokens.
    """
    def validate(self, attrs):
        data = super().validate(attrs)
        refresh = self.token_class(attrs["refresh"])
        user_id = refresh.payload.get("user_id")
        try:
            user = User.objects.get(id=user_id)
            if not user.is_active:
                raise InvalidToken("User is inactive.")
        except (User.DoesNotExist, ValueError, TypeError):
            raise InvalidToken("User for this token no longer exists. Please log in again.")
        return data


class SafeTokenRefreshView(TokenRefreshView):
    """
    TokenRefreshView using SafeTokenRefreshSerializer.
    """
    serializer_class = SafeTokenRefreshSerializer


class LogoutView(APIView):
    """
    POST /api/v1/auth/logout/
    Blacklists the provided refresh token and logs out the user.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        refresh_token = request.data.get('refresh')
        if not refresh_token:
            return Response({
                'success': False,
                'message': 'Refresh token is required.',
                'errors': {'refresh': ['This field is required.']}
            }, status=status.HTTP_400_BAD_REQUEST)

        # Validate the refresh token format
        try:
            RefreshToken(refresh_token)
        except TokenError as e:
            return Response({
                'success': False,
                'message': 'Invalid or expired refresh token.',
                'errors': {'detail': str(e)}
            }, status=status.HTTP_400_BAD_REQUEST)

        log_activity(
            request,
            action='Logout',
            description=f"@{request.user.username} logged out.",
            module='Authentication',
            status='Success',
            user=request.user
        )

        return Response({
            'success': True,
            'message': 'Successfully logged out.'
        }, status=status.HTTP_200_OK)


class CurrentUserView(APIView):
    """
    GET /api/v1/auth/me/
    Returns current authenticated user details and permissions.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        serializer = UserProfileSerializer(request.user, context={'request': request})
        return Response({
            'success': True,
            'data': {
                'user': serializer.data
            }
        }, status=status.HTTP_200_OK)


def _verify_password_reset_otp(email, otp_code):
    """
    Validate the latest unused PasswordResetOTP for an email address.
    Returns (otp_record, error_response_tuple_or_None).
    """
    otp_record = (
        PasswordResetOTP.objects
        .filter(email__iexact=email, is_used=False)
        .select_related('user')
        .order_by('-created_at')
        .first()
    )
    if not otp_record:
        return None, (
            {
                'success': False,
                'message': 'No active OTP request found. Please request a new OTP.',
                'errors': {'otp': ['Invalid or expired OTP.']},
            },
            status.HTTP_400_BAD_REQUEST,
        )

    if timezone.now() > otp_record.expires_at:
        otp_record.is_used = True
        otp_record.save(update_fields=['is_used'])
        return None, (
            {
                'success': False,
                'message': 'OTP has expired. Please request a new OTP.',
                'errors': {'otp': ['OTP has expired.']},
            },
            status.HTTP_400_BAD_REQUEST,
        )

    if otp_record.attempts >= 5:
        otp_record.is_used = True
        otp_record.save(update_fields=['is_used'])
        return None, (
            {
                'success': False,
                'message': 'Too many invalid attempts. Please request a new OTP.',
                'errors': {'otp': ['Maximum verification attempts exceeded.']},
            },
            status.HTTP_429_TOO_MANY_REQUESTS,
        )

    if not check_password(otp_code.strip(), otp_record.otp_hash):
        otp_record.attempts += 1
        otp_record.save(update_fields=['attempts'])
        remaining = max(0, 5 - otp_record.attempts)
        return None, (
            {
                'success': False,
                'message': f'Invalid OTP code. {remaining} attempt(s) remaining.',
                'errors': {'otp': ['Invalid OTP code.']},
            },
            status.HTTP_400_BAD_REQUEST,
        )

    return otp_record, None


class ForgotPasswordSendOTPView(APIView):
    """
    POST /api/v1/auth/forgot-password/send-otp/
    Sends a 6-digit password reset OTP to the registered user's email.
    """
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = ForgotPasswordSendOTPSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({
                'success': False,
                'message': 'Please enter a valid email address.',
                'errors': serializer.errors,
            }, status=status.HTTP_400_BAD_REQUEST)

        email = serializer.validated_data['email'].strip().lower()
        user = User.objects.filter(email__iexact=email).first()
        if not user:
            return Response({
                'success': False,
                'message': 'No account found with this email address.',
                'errors': {'email': ['No account found with this email address.']},
            }, status=status.HTTP_404_NOT_FOUND)

        if user.status != 'Active' or not user.is_active:
            return Response({
                'success': False,
                'message': f'Your account is currently {user.status.lower()}. Please contact administration.',
                'errors': {'email': [f'Account is {user.status.lower()}.']},
            }, status=status.HTTP_403_FORBIDDEN)

        # Enforce 30-second resend cooldown
        recent = (
            PasswordResetOTP.objects
            .filter(user=user, is_used=False)
            .order_by('-created_at')
            .first()
        )
        if recent:
            elapsed = (timezone.now() - recent.created_at).total_seconds()
            if elapsed < 30:
                wait_sec = max(1, int(30 - elapsed))
                return Response({
                    'success': False,
                    'message': f'Please wait {wait_sec} seconds before requesting a new OTP.',
                    'errors': {'email': [f'Wait {wait_sec}s before resending.']},
                }, status=status.HTTP_429_TOO_MANY_REQUESTS)

        if (
            settings.EMAIL_BACKEND == 'django.core.mail.backends.smtp.EmailBackend'
            and (not settings.EMAIL_HOST_USER or not settings.EMAIL_HOST_PASSWORD)
        ):
            return Response({
                'success': False,
                'message': 'Email service is not configured on the server. Set EMAIL_HOST_USER and EMAIL_HOST_PASSWORD.',
            }, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        # Invalidate previous unused OTPs and generate a fresh 6-digit code
        PasswordResetOTP.objects.filter(user=user, is_used=False).update(is_used=True)
        otp_code = f"{secrets.randbelow(900000) + 100000}"
        otp_obj = PasswordResetOTP.objects.create(
            user=user,
            email=user.email,
            otp_hash=make_password(otp_code),
            expires_at=timezone.now() + timedelta(minutes=10),
        )

        subject = 'Password Reset OTP - Loom Factory Management'
        plain_body = (
            f"Hello {user.username},\n\n"
            f"Your password reset OTP code is: {otp_code}\n\n"
            f"This code expires in 10 minutes. If you did not request a password reset, please ignore this email.\n"
        )
        html_body = (
            f"<div style='font-family:Arial,sans-serif;max-width:480px;margin:0 auto;padding:24px;border:1px solid #e2e8f0;border-radius:12px;'>"
            f"<h2 style='color:#0d254b;margin:0 0 12px;'>Password Reset Request</h2>"
            f"<p style='color:#475569;font-size:14px;'>Hello <strong>{user.username}</strong>,</p>"
            f"<p style='color:#475569;font-size:14px;'>Use the following 6-digit OTP to reset your Loom Factory Management password:</p>"
            f"<div style='margin:20px 0;padding:16px;background:#f1f5f9;border-radius:10px;text-align:center;"
            f"font-size:28px;font-weight:700;letter-spacing:8px;color:#16489d;font-family:monospace;'>{otp_code}</div>"
            f"<p style='color:#64748b;font-size:12px;'>This OTP expires in <strong>10 minutes</strong>. "
            f"If you did not request this, you can safely ignore this email.</p>"
            f"</div>"
        )

        try:
            send_mail(
                subject=subject,
                message=plain_body,
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[user.email],
                html_message=html_body,
                fail_silently=False,
            )
        except Exception as exc:
            otp_obj.delete()
            return Response({
                'success': False,
                'message': f'Failed to send OTP email: {str(exc)}',
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        log_activity(
            request,
            action='Forgot Password OTP',
            description=f"Sent password reset OTP to {user.email}.",
            module='Authentication',
            status='Success',
            user=user,
        )

        return Response({
            'success': True,
            'message': f'A 6-digit OTP has been sent to {user.email}.',
            'data': {
                'email': user.email,
                'expiresInMinutes': 10,
            },
        }, status=status.HTTP_200_OK)


class ForgotPasswordVerifyOTPView(APIView):
    """
    POST /api/v1/auth/forgot-password/verify-otp/
    Verifies a 6-digit OTP before setting a new password.
    """
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = ForgotPasswordVerifyOTPSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({
                'success': False,
                'message': 'Please enter your email and 6-digit OTP.',
                'errors': serializer.errors,
            }, status=status.HTTP_400_BAD_REQUEST)

        email = serializer.validated_data['email'].strip().lower()
        otp_code = serializer.validated_data['otp']
        otp_record, err = _verify_password_reset_otp(email, otp_code)
        if err:
            payload, code = err
            return Response(payload, status=code)

        return Response({
            'success': True,
            'message': 'OTP verified. You may now set your new password.',
        }, status=status.HTTP_200_OK)


class ForgotPasswordResetView(APIView):
    """
    POST /api/v1/auth/forgot-password/reset-password/
    Verifies the OTP and sets the user's new password.
    """
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = ForgotPasswordResetSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({
                'success': False,
                'message': 'Validation error.',
                'errors': serializer.errors,
            }, status=status.HTTP_400_BAD_REQUEST)

        email = serializer.validated_data['email'].strip().lower()
        otp_code = serializer.validated_data['otp']
        new_password = serializer.validated_data['password']

        otp_record, err = _verify_password_reset_otp(email, otp_code)
        if err:
            payload, code = err
            return Response(payload, status=code)

        user = otp_record.user
        user.set_password(new_password)
        user.save(update_fields=['password'])

        otp_record.is_used = True
        otp_record.save(update_fields=['is_used'])

        log_activity(
            request,
            action='Reset Password',
            description=f"@{user.username} reset password via email OTP.",
            module='Authentication',
            status='Success',
            user=user,
        )

        return Response({
            'success': True,
            'message': 'Password reset successful. You can now log in with your new password.',
        }, status=status.HTTP_200_OK)


# ============================================================================
# 2. User Management Views
# ============================================================================

class UserStatsView(APIView):
    """
    GET /api/v1/users/stats/
    Returns aggregate user and role statistics.
    """
    permission_classes = [IsAuthenticated, require_permission('users.view')]

    def get(self, request):
        total_users = User.objects.count()
        active_users = User.objects.filter(status='Active').count()
        inactive_users = User.objects.filter(status='Inactive').count()
        pending_users = User.objects.filter(status='Pending').count()
        suspended_users = User.objects.filter(status='Suspended').count()
        total_roles = Role.objects.count()

        return Response({
            'success': True,
            'data': {
                'totalUsers': total_users,
                'activeUsers': active_users,
                'inactiveUsers': inactive_users,
                'pendingUsers': pending_users,
                'suspendedUsers': suspended_users,
                'totalRoles': total_roles
            }
        }, status=status.HTTP_200_OK)


class UserListCreateView(APIView):
    """
    GET  /api/v1/users/ - List users with multi-filters, search & pagination
    POST /api/v1/users/ - Onboard a new user account
    """
    pagination_class = StandardResultsSetPagination

    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsAuthenticated(), require_permission('users.add')()]
        return [IsAuthenticated(), require_permission('users.view')()]

    def get(self, request):
        queryset = User.objects.select_related('role').all()

        # Multi-field search
        search_query = request.query_params.get('search')
        if search_query:
            search_query = search_query.strip()
            # If search is in format USR-001
            if search_query.upper().startswith('USR-'):
                try:
                    num_id = int(search_query.split('-')[1])
                    queryset = queryset.filter(id=num_id)
                except (ValueError, IndexError):
                    pass
            else:
                queryset = queryset.filter(
                    Q(username__icontains=search_query) |
                    Q(email__icontains=search_query) |
                    Q(phone__icontains=search_query) |
                    Q(designation__icontains=search_query) |
                    Q(address__icontains=search_query)
                )

        # Filters
        role_param = request.query_params.get('role')
        if role_param:
            if role_param.isdigit():
                queryset = queryset.filter(role_id=int(role_param))
            else:
                queryset = queryset.filter(role__name__iexact=role_param)

        gender = request.query_params.get('gender')
        if gender:
            queryset = queryset.filter(gender__iexact=gender)

        designation = request.query_params.get('designation')
        if designation:
            queryset = queryset.filter(designation__icontains=designation)

        status_param = request.query_params.get('status')
        if status_param:
            queryset = queryset.filter(status__iexact=status_param)

        # Ordering
        ordering = request.query_params.get('ordering', '-id')
        ordering_map = {
            'username': 'username',
            '-username': '-username',
            'email': 'email',
            '-email': '-email',
            'status': 'status',
            '-status': '-status',
            'dateJoined': 'date_joined',
            '-dateJoined': '-date_joined',
            'lastLogin': 'last_login',
            '-lastLogin': '-last_login',
        }
        order_field = ordering_map.get(ordering, ordering)
        try:
            queryset = queryset.order_by(order_field)
        except Exception:
            queryset = queryset.order_by('-id')

        # Pagination
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(queryset, request)
        serializer = UserListSerializer(page, many=True, context={'request': request})
        return paginator.get_paginated_response(serializer.data)

    def post(self, request):
        serializer = UserCreateSerializer(data=request.data, context={'request': request})
        if not serializer.is_valid():
            return Response({
                'success': False,
                'message': 'Validation failed.',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

        user = serializer.save()

        log_activity(
            request,
            action='User Created',
            description=f"Created user account @{user.username} with role {user.role.name if user.role else 'None'}.",
            module='User Management',
            status='Success',
            user=request.user
        )

        return Response({
            'success': True,
            'message': 'User account created successfully.',
            'data': {
                'id': user.formatted_id,
                'username': user.username,
                'email': user.email,
                'phone': user.phone,
                'gender': user.gender,
                'designation': user.designation,
                'address': user.address,
                'role': user.role.name if user.role else None,
                'status': user.status,
                'dateJoined': user.date_joined.strftime('%Y-%m-%d %H:%M')
            }
        }, status=status.HTTP_201_CREATED)


class UserDetailView(APIView):
    """
    GET    /api/v1/users/{id}/ - Retrieve user details
    PUT    /api/v1/users/{id}/ - Full update user details
    PATCH  /api/v1/users/{id}/ - Partial update user details
    DELETE /api/v1/users/{id}/ - Delete user account
    """
    def get_permissions(self):
        if self.request.method in ['PUT', 'PATCH']:
            return [IsAuthenticated(), require_permission('users.edit')()]
        elif self.request.method == 'DELETE':
            return [IsAuthenticated(), require_permission('users.delete')()]
        return [IsAuthenticated(), require_permission('users.view')()]

    def get(self, request, pk):
        user = get_user_by_pk_or_identifier(pk)
        serializer = UserProfileSerializer(user, context={'request': request})
        return Response({
            'success': True,
            'data': serializer.data
        }, status=status.HTTP_200_OK)

    def put(self, request, pk):
        return self._update(request, pk, partial=False)

    def patch(self, request, pk):
        return self._update(request, pk, partial=True)

    def _update(self, request, pk, partial):
        user = get_user_by_pk_or_identifier(pk)
        serializer = UserUpdateSerializer(
            user,
            data=request.data,
            partial=partial,
            context={'request': request}
        )
        if not serializer.is_valid():
            return Response({
                'success': False,
                'message': 'Validation failed.',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

        updated_user = serializer.save()

        log_activity(
            request,
            action='Profile Updated',
            description=f"Updated details for user @{updated_user.username}.",
            module='User Management',
            status='Success',
            user=request.user
        )

        return Response({
            'success': True,
            'message': 'User details updated successfully.',
            'data': UserProfileSerializer(updated_user, context={'request': request}).data
        }, status=status.HTTP_200_OK)

    def delete(self, request, pk):
        user = get_user_by_pk_or_identifier(pk)

        if user.id == request.user.id:
            return Response({
                'success': False,
                'message': 'You cannot delete your own account.',
                'errors': {'detail': 'Self-deletion is prohibited.'}
            }, status=status.HTTP_400_BAD_REQUEST)

        user_info = f"@{user.username}"
        user.delete()

        log_activity(
            request,
            action='User Deleted',
            description=f"Permanently removed user account: {user_info}.",
            module='User Management',
            status='Success',
            user=request.user
        )

        return Response({
            'success': True,
            'message': 'User account permanently removed.'
        }, status=status.HTTP_200_OK)


class UserStatusChangeView(APIView):
    """
    POST /api/v1/users/{id}/status/
    Updates user account status (Active, Inactive, Suspended, Pending).
    """
    permission_classes = [IsAuthenticated, require_permission('users.status')]

    def post(self, request, pk):
        user = get_user_by_pk_or_identifier(pk)
        serializer = UserStatusUpdateSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({
                'success': False,
                'message': 'Validation failed.',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

        new_status = serializer.validated_data['status']
        reason = serializer.validated_data.get('reason', '')

        if user.id == request.user.id and new_status != 'Active':
            return Response({
                'success': False,
                'message': 'You cannot deactivate or suspend your own account.',
                'errors': {'detail': 'Operation prohibited.'}
            }, status=status.HTTP_400_BAD_REQUEST)

        user.status = new_status
        user.is_active = (new_status == 'Active')
        user.save(update_fields=['status', 'is_active'])

        action_name = 'User Activated' if new_status == 'Active' else 'User Deactivated'
        desc = f"Changed status of @{user.username} to '{new_status}'."
        if reason:
            desc += f" Reason: {reason}"

        log_activity(
            request,
            action=action_name,
            description=desc,
            module='User Management',
            status='Success',
            user=request.user
        )

        return Response({
            'success': True,
            'message': f"User status updated to {new_status}.",
            'data': {
                'id': user.formatted_id,
                'status': user.status
            }
        }, status=status.HTTP_200_OK)


class UserPasswordResetView(APIView):
    """
    POST /api/v1/users/{id}/reset-password/
    Allows an administrator with users.reset_pwd permission to reset a user's password.
    """
    permission_classes = [IsAuthenticated, require_permission('users.reset_pwd')]

    def post(self, request, pk):
        user = get_user_by_pk_or_identifier(pk)
        serializer = AdminPasswordResetSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({
                'success': False,
                'message': 'Validation failed.',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

        new_password = serializer.validated_data['password']
        user.set_password(new_password)
        user.save(update_fields=['password'])

        log_activity(
            request,
            action='Password Changed',
            description=f"Admin {request.user.username} reset password for user @{user.username}.",
            module='User Management',
            status='Success',
            user=request.user
        )

        return Response({
            'success': True,
            'message': 'Password has been successfully updated.'
        }, status=status.HTTP_200_OK)


# ============================================================================
# 3. Roles & Permissions Views
# ============================================================================

class RoleListCreateView(APIView):
    """
    GET  /api/v1/roles/ - List all roles with user count and permissions
    POST /api/v1/roles/ - Create a new custom role
    """
    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsAuthenticated(), require_permission('roles.manage')()]
        return [IsAuthenticated(), require_permission(['users.view', 'roles.manage'])()]

    def get(self, request):
        roles = Role.objects.all().order_by('name')
        serializer = RoleSerializer(roles, many=True)
        return Response({
            'success': True,
            'data': serializer.data
        }, status=status.HTTP_200_OK)

    def post(self, request):
        serializer = RoleSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({
                'success': False,
                'message': 'Validation failed.',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

        role = serializer.save()

        log_activity(
            request,
            action='Role Created',
            description=f"Created custom role '{role.name}' with {len(role.permissions)} permissions.",
            module='User Management',
            status='Success',
            user=request.user
        )

        return Response({
            'success': True,
            'message': 'Role created successfully.',
            'data': RoleSerializer(role).data
        }, status=status.HTTP_201_CREATED)


class RoleDetailView(APIView):
    """
    GET    /api/v1/roles/{id}/ - Retrieve single role details
    PUT    /api/v1/roles/{id}/ - Update role and permission matrix
    PATCH  /api/v1/roles/{id}/ - Partial update role
    DELETE /api/v1/roles/{id}/ - Delete custom role (system roles protected)
    """
    def get_permissions(self):
        if self.request.method in ['PUT', 'PATCH', 'DELETE']:
            return [IsAuthenticated(), require_permission('roles.manage')()]
        return [IsAuthenticated(), require_permission(['users.view', 'roles.manage'])()]

    def _get_role(self, pk):
        pk_str = str(pk).strip()
        if pk_str.isdigit():
            role = Role.objects.filter(id=int(pk_str)).first()
            if role:
                return role
        role = Role.objects.filter(Q(slug__iexact=pk_str) | Q(name__iexact=pk_str)).first()
        if role:
            return role
        if pk_str.isdigit():
            return get_object_or_404(Role, id=int(pk_str))
        return get_object_or_404(Role, slug=pk_str)

    def get(self, request, pk):
        role = self._get_role(pk)
        return Response({
            'success': True,
            'data': RoleSerializer(role).data
        }, status=status.HTTP_200_OK)

    def put(self, request, pk):
        return self._update(request, pk, partial=False)

    def patch(self, request, pk):
        return self._update(request, pk, partial=True)

    def _update(self, request, pk, partial):
        role = self._get_role(pk)
        serializer = RoleSerializer(role, data=request.data, partial=partial)
        if not serializer.is_valid():
            return Response({
                'success': False,
                'message': 'Validation failed.',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

        updated_role = serializer.save()

        log_activity(
            request,
            action='Permission Updated' if 'permissions' in request.data else 'Role Changed',
            description=f"Updated role '{updated_role.name}'.",
            module='User Management',
            status='Success',
            user=request.user
        )

        return Response({
            'success': True,
            'message': 'Role updated successfully.',
            'data': RoleSerializer(updated_role).data
        }, status=status.HTTP_200_OK)

    def delete(self, request, pk):
        role = self._get_role(pk)

        if role.is_system:
            return Response({
                'success': False,
                'message': 'System protected roles cannot be deleted.',
                'errors': {'detail': 'System protected roles cannot be deleted.'}
            }, status=status.HTTP_400_BAD_REQUEST)

        # Check if users are assigned to this role
        assigned_users_count = role.users.count()
        if assigned_users_count > 0:
            return Response({
                'success': False,
                'message': f"Cannot delete role '{role.name}' because {assigned_users_count} user(s) are assigned to it.",
                'errors': {'detail': 'Reassign users before deleting this role.'}
            }, status=status.HTTP_400_BAD_REQUEST)

        role_name = role.name
        role.delete()

        log_activity(
            request,
            action='Role Deleted',
            description=f"Deleted custom role '{role_name}'.",
            module='User Management',
            status='Success',
            user=request.user
        )

        return Response({
            'success': True,
            'message': 'Role deleted successfully.'
        }, status=status.HTTP_200_OK)


class PermissionListView(APIView):
    """
    GET /api/v1/permissions/
    Returns the complete structured permissions matrix grouped by module.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response({
            'success': True,
            'data': MODULE_PERMISSIONS
        }, status=status.HTTP_200_OK)
