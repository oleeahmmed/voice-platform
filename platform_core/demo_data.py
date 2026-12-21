"""Two demo businesses. Everything here can also be typed into the admin panel."""

ORDER_NUMBER = {'name': 'order_number', 'description': 'The order number, for example 4821.'}
CUSTOMER_NAME = {'name': 'customer_name', 'description': 'The full name on the order.'}

BUSINESSES = [
    {
        'business': {
            'name': 'FreshCart', 'industry': 'online grocery', 'timezone': 'America/Chicago',
        },
        'agent': {
            'name': 'Mia',
            'greeting': (
                "Hi, thanks for calling FreshCart. I'm Mia, an AI assistant, "
                'and this call may be recorded. How can I help you today?'
            ),
            'instructions': (
                'Help callers check the status of an order, report a problem with an order, '
                'and answer general questions about FreshCart. Be warm and patient. '
                'If a caller is upset, apologize once and focus on solving the problem.'
            ),
        },
        'knowledge': {
            'Delivery hours': 'We deliver every day from 8 AM to 9 PM Central Time.',
            'Delivery fee': (
                'Delivery is free for orders over 50 dollars. Below that, the fee is 5 dollars.'
            ),
            'Damaged or missing items': (
                'Customers can report a damaged or missing item within 48 hours of delivery. '
                'Our team reviews every report. Never promise a refund on the call.'
            ),
            'Cancelling an order': 'An order can be cancelled until it is out for delivery.',
        },
        'connection': {'name': 'FreshCart system', 'auth_type': 'api_key'},
        'tools': [
            {
                'name': 'order_status',
                'description': (
                    'Use when a caller asks where an order is or when it arrives. '
                    'First ask for the order number and the full name on the order.'
                ),
                'method': 'POST',
                'path': '/api/tools/order-status/',
                'response_fields': 'order_number\nstatus\nexpected_delivery',
                'parameters': [ORDER_NUMBER, CUSTOMER_NAME],
            },
            {
                'name': 'create_ticket',
                'description': (
                    'Use when a caller reports a problem with an order. First ask for the '
                    'order number, the full name on the order and what went wrong.'
                ),
                'method': 'POST',
                'path': '/api/tools/create-ticket/',
                'response_fields': 'ticket_number\nstatus',
                'parameters': [
                    ORDER_NUMBER,
                    CUSTOMER_NAME,
                    {'name': 'problem', 'description': 'What went wrong, in one or two sentences.'},
                ],
            },
        ],
    },
    {
        # A different style of API: Bearer login, GET with a query, a value inside the
        # path, camelCase names, nested answers and a fixed value.
        'business': {
            'name': 'Bright Dental', 'industry': 'dental clinic', 'timezone': 'America/New_York',
        },
        'agent': {
            'name': 'Leo',
            'greeting': (
                "Hello, thanks for calling Bright Dental. I'm Leo, an AI assistant, "
                'and this call may be recorded. How can I help?'
            ),
            'instructions': (
                'Help callers find an open time and book a dental appointment, and answer general '
                'questions about the clinic. Never give medical advice or a diagnosis. '
                'Before booking, repeat the name, date and time and wait for a clear yes.'
            ),
        },
        'knowledge': {
            'Opening hours': 'Monday to Friday, 9 AM to 5 PM Eastern Time. Closed on weekends.',
            'New patients': 'New patients are welcome and should arrive 15 minutes early.',
            'Emergencies': (
                'For severe swelling, heavy bleeding or trouble breathing, '
                'tell the caller to hang up and call 911.'
            ),
        },
        'connection': {'name': 'Clinic booking', 'auth_type': 'bearer'},
        'tools': [
            {
                'name': 'find_open_times',
                'description': (
                    'Use to see which times are open on a day. First ask which day the caller '
                    'prefers. Offer at most three times.'
                ),
                'method': 'GET',
                'path': '/api/clinic/{office}/open-times/',
                'response_fields': 'day.label\nday.openTimes\nday.note',
                'parameters': [
                    {
                        'name': 'office', 'source': 'fixed', 'fixed_value': 'main',
                        'location': 'path',
                    },
                    {
                        'name': 'date', 'location': 'query',
                        'description': 'The day as YYYY-MM-DD, worked out from the current date.',
                    },
                ],
            },
            {
                'name': 'book_appointment',
                'description': (
                    'Use only after the caller chose an open time and confirmed name, date and '
                    'time with a clear yes.'
                ),
                'method': 'POST',
                'path': '/api/clinic/{office}/appointments/',
                'response_fields': 'appointment.code\nappointment.when\nappointment.status',
                'parameters': [
                    {
                        'name': 'office', 'source': 'fixed', 'fixed_value': 'main',
                        'location': 'path',
                    },
                    {
                        'name': 'patient_name', 'api_name': 'patientName',
                        'description': "The patient's full name.",
                    },
                    {
                        'name': 'contact_phone', 'api_name': 'phoneNumber',
                        'description': 'A phone number for questions about the appointment.',
                    },
                    {'name': 'date', 'description': 'The day as YYYY-MM-DD.'},
                    {
                        'name': 'time',
                        'description': 'One of the open times, exactly as listed, like 9:00 AM.',
                    },
                ],
            },
        ],
    },
]
